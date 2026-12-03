import logging
import os
import re
import time
import asyncio
from urllib.parse import urlparse
import yt_dlp
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

# ലോഗിങ് സെറ്റ് ചെയ്യുക
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

# എൻവയോൺമെന്റ് വേരിയബിളുകൾ
API_ID = os.environ.get("API_ID")
API_HASH = os.environ.get("API_HASH")
BOT_TOKEN = os.environ.get("BOT_TOKEN")

# വലിയ URL-കൾ സേവ് ചെയ്തു വെക്കാനുള്ള ഡിക്ഷണറി
USER_URLS = {}

# ഇവന്റ് ലൂപ്പ് സെറ്റ് ചെയ്യുന്നു
try:
    loop = asyncio.get_event_loop()
except RuntimeError:
    loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

# Pyrogram ക്라이언트 initialization
app = Client(
    "jiohotstar_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN
)


# ==============================================================================
# ഡൈനാമിക് ഫയൽ നെയിം & സീസൺ/എപ്പിസോഡ് ബിൽഡർ (ഏത് ഷോയ്ക്കും എപ്പിസോഡിനും)
# ==============================================================================
def _slug_to_dotted_title(slug: str) -> str:
    """
    URL slug-നെ (ഉദാ: 'mazha-thorum-munpe' -> 'Mazha.Thorum.Munpe')
    ഡോട്ട്-സെപ്പറേറ്റഡ് ടൈറ്റിൽ കേസ് ആക്കി മാറ്റുന്നു.
    """
    if not slug:
        return ""
    words = [w for w in re.split(r"[-_\s]+", slug.strip()) if w]
    return ".".join(w.capitalize() for w in words)


def _format_season_episode(season_num, episode_num) -> str:
    """
    സീസൺ, എപ്പിസോഡ് നമ്പറുകളെ S01E488 പോലെയുള്ള ഫോർമാറ്റിലേക്ക് മാറ്റുന്നു.
    എപ്പിസോഡ് നമ്പർ ചെറുതായാലും (E5) വലുതായാലും (E1240) കൃത്യമായി ഉൾക്കൊള്ളും.
    """
    parts = []
    if season_num is not None and str(season_num).strip() != "":
        try:
            s_val = int(re.findall(r"\d+", str(season_num))[0])
            parts.append(f"S{s_val:02d}")
        except (ValueError, IndexError):
            pass

    if episode_num is not None and str(episode_num).strip() != "":
        try:
            e_val = int(re.findall(r"\d+", str(episode_num))[0])
            # സാധാരണ 2 ഡിജിറ്റ് (E01) മുതൽ എത്ര വലിയ എപ്പിസോഡും (E488, E1200) ശരിയായി വരും
            parts.append(f"E{e_val:02d}" if e_val < 100 else f"E{e_val}")
        except (ValueError, IndexError):
            pass

    return "".join(parts)


def extract_show_and_episode_from_url(url: str) -> dict:
    """
    Hotstar URL-ൽ നിന്ന് ഷോയുടെ പേരും എപ്പിസോഡ് ടൈറ്റിലും വേർതിരിച്ചെടുക്കുന്നു.
    ഉദാ: /shows/<show-slug>/<show-id>/<episode-slug>/<episode-id>/watch
    """
    parsed = urlparse(url)
    segments = [seg for seg in parsed.path.split("/") if seg]

    show_slug = ""
    episode_slug = ""

    if "shows" in segments:
        idx = segments.index("shows")
        if len(segments) > idx + 1:
            show_slug = segments[idx + 1]
        if len(segments) > idx + 3 and segments[idx + 3] != "watch":
            episode_slug = segments[idx + 3]

    return {
        "show_name": _slug_to_dotted_title(show_slug),
        "episode_title": _slug_to_dotted_title(episode_slug),
    }


def fetch_season_episode_details(url: str, info: dict) -> tuple:
    """
    [ഡീറ്റെയിൽസ് എടുക്കുന്ന ഭാഗം]
    ലിങ്കിൽ നേരിട്ട് ഇല്ലാത്ത Season, Episode നമ്പറുകൾ എടുക്കുന്നു.
    1. ആദ്യം yt_dlp extract_info നൽകുന്ന info ഡിക്ഷണറിയിൽ season_number / episode_number ഉണ്ടോ എന്ന് നോക്കും.
    2. ഇല്ലെങ്കിൽ, ഇവിടെ നിങ്ങളുടെ ഡീറ്റെയിൽസ് ഫെച്ച് ലോജിക് (API / പേജ് / മെറ്റാഡാറ്റ)
       ചേർത്ത് (season_num, episode_num) റിട്ടേൺ ചെയ്യാം.
    """
    season_num = info.get("season_number")
    episode_num = info.get("episode_number")

    # ചിലപ്പോൾ title അല്ലെങ്കിൽ description-ൽ S01E488 / Episode 488 എന്നുണ്ടാകാം
    combined_text = f"{info.get('title', '')} {info.get('description', '')}"
    if season_num is None:
        m_season = re.search(r"(?:season|s)\s*0*(\d+)", combined_text, re.IGNORECASE)
        if m_season:
            season_num = int(m_season.group(1))

    if episode_num is None:
        m_ep = re.search(r"(?:episode|ep|e)\s*0*(\d+)", combined_text, re.IGNORECASE)
        if m_ep:
            episode_num = int(m_ep.group(1))

    # --- ഇവിടെ നിങ്ങളുടെ ലിങ്ക് തുറന്ന് ഡീറ്റെയിൽസ് എടുക്കുന്ന കോഡ് ചേർക്കാം ---
    # ഉദാഹരണം:
    # if season_num is None or episode_num is None:
    #     season_num, episode_num = get_details_from_link(url)
    # -----------------------------------------------------------------------

    return season_num, episode_num


def build_formatted_filename(url: str, info: dict, media_type: str, quality: str) -> str:
    """
    സ്ക്രീൻഷോട്ടിലെ മാതൃകയിൽ ഡൈനാമിക് ആയി ഫയൽ നെയിം (എക്സ്റ്റൻഷൻ ഇല്ലാതെ) നിർമ്മിക്കുന്നു:
    ഉദാ: Mazha.Thorum.Munpe.S01E488.Aleena.Enjoys.a.Lovely.Outing.720p.HS.WEB-DL
    """
    url_parts = extract_show_and_episode_from_url(url)

    show_name = url_parts["show_name"] or _slug_to_dotted_title(info.get("series") or info.get("title") or "Hotstar.Show")
    episode_title = url_parts["episode_title"] or _slug_to_dotted_title(info.get("episode") or "")

    season_num, episode_num = fetch_season_episode_details(url, info)
    se_tag = _format_season_episode(season_num, episode_num)

    # ഓരോ ഭാഗവും കാലിയല്ലെങ്കിൽ മാത്രം ഡോട്ട് (.) ചേർത്ത് യോജിപ്പിക്കുന്നു
    name_chunks = [show_name]
    if se_tag:
        name_chunks.append(se_tag)
    if episode_title and episode_title.lower() != show_name.lower():
        name_chunks.append(episode_title)

    if media_type == "audio":
        name_chunks.extend(["MP3", "HS", "WEB-DL"])
    else:
        name_chunks.extend([f"{quality}p", "HS", "WEB-DL"])

    raw_base = ".".join(chunk for chunk in name_chunks if chunk)
    # ഫയൽ നെയിമിൽ വരാൻ പാടില്ലാത്ത അക്ഷരങ്ങൾ വൃത്തിയാക്കുന്നു
    clean_base = re.sub(r'[\\/*?:"<>|]+', "", raw_base)
    clean_base = re.sub(r"\.{2,}", ".", clean_base).strip(".")
    return clean_base


# ലൈവ് പ്രോഗ്രസ് ബാർ ഹുക്ക്
def get_progress_hook(client, message):
    last_update_time = 0
    def progress_hook(d):
        nonlocal last_update_time
        if d['status'] == 'downloading':
            current_time = time.time()
            if current_time - last_update_time > 3:
                percentage = d.get('_percent_str', '0%').strip()
                speed = d.get('_speed_str', 'N/A').strip()
                eta = d.get('_eta_str', 'N/A').strip()
                try:
                    asyncio.run_coroutine_threadsafe(
                        message.edit_text(
                            f"📥 Downloading...\n\n"
                            f"📊 Percentage: {percentage}\n"
                            f"🚀 Speed: {speed}\n"
                            f"⏱️ ETA: {eta}"
                        ),
                        client.loop
                    )
                except Exception:
                    pass
                last_update_time = current_time
    return progress_hook


# /start കമാൻഡ് (ഇംഗ്ലീഷിലുള്ള വെൽക്കം മെസ്സേജ്)
@app.on_message(filters.command("start") & filters.private)
async def start_command(client, message):
    await message.reply_text(
        "👋 Hello! Welcome to JioHotstar Downloader Bot.\n\n"
        "Send any JioHotstar link, and you can download it as MP3 Audio or Video!"
    )


# https ലിങ്കുകൾ ഉൾപ്പെടെയുള്ള ഹോസ്റ്റാർ ലിങ്കുകൾ ഓട്ടോമാറ്റിക്കായി തിരിച്ചറിയുന്ന ഹാൻഡ്‌ലർ
@app.on_message(filters.text & filters.private & ~filters.command("start"))
async def get_link(client, message):
    url = message.text.strip()
    user_id = message.from_user.id

    # ലിങ്കിൽ hotstar.com ഉണ്ടോ എന്ന് പരിശോധിക്കുന്നു
    if "hotstar.com" in url:
        USER_URLS[user_id] = url
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🎵 Extract MP3 Audio (Recommended)", callback_data="dl|audio|mp3")
            ],
            [
                InlineKeyboardButton("📹 720p Video", callback_data="dl|video|720"),
                InlineKeyboardButton("📹 480p Video", callback_data="dl|video|480")
            ]
        ])
        await message.reply_text("📥 JioHotstar link detected! Please select your required format:", reply_markup=keyboard)
    else:
        await message.reply_text("❌ Please send a valid JioHotstar link.")


# ഡൗൺലോഡ് പ്രോസസ്സ് ഹാൻഡ്‌ലർ
@app.on_callback_query(filters.regex("^dl\|"))
async def download_media(client, callback_query: CallbackQuery):
    data_parts = callback_query.data.split("|")
    media_type = data_parts[1] # video അല്ലെങ്കിൽ audio
    quality = data_parts[2]

    user_id = callback_query.from_user.id
    url = USER_URLS.get(user_id)

    if not url:
        await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
        return

    # ആദ്യം മെറ്റാഡാറ്റ/ഡീറ്റെയിൽസ് എടുത്ത് ഡൈനാമിക് ഫയൽ നെയിം തയ്യാറാക്കുന്നു
    base_opts = {}
    if os.path.exists("cookies.txt"):
        base_opts['cookiefile'] = "cookies.txt"

    with yt_dlp.YoutubeDL(base_opts) as ydl_info:
        info = ydl_info.extract_info(url, download=False)

    formatted_base = build_formatted_filename(url, info, media_type, quality)

    if media_type == "audio":
        status_msg = await callback_query.message.edit_text("🎵 Extracting MP3 audio... Please wait...")
        ydl_opts = {
            'format': 'bestaudio/best',
            'outtmpl': f'downloads/{formatted_base}.%(ext)s',
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '192',
            }],
            'progress_hooks': [get_progress_hook(client, status_msg)],
        }
    else:
        status_msg = await callback_query.message.edit_text(f"📥 Downloading {quality}p video... Please wait...")
        ydl_opts = {
            'format': f'bestvideo[height<={quality}]+bestaudio/best[height<={quality}]/best',
            'outtmpl': f'downloads/{formatted_base}.%(ext)s',
            'progress_hooks': [get_progress_hook(client, status_msg)],
        }

    # cookies.txt ഫയൽ ഉണ്ടെങ്കിൽ ഉപയോഗിക്കുന്നു
    if os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"

    try:
        os.makedirs("downloads", exist_ok=True)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)

            if media_type == "audio":
                filename = os.path.splitext(filename)[0] + ".mp3"

        display_name = os.path.basename(filename)
        await status_msg.edit_text("📤 Uploading to Telegram...")

        if media_type == "audio":
            await client.send_audio(
                chat_id=callback_query.message.chat.id,
                audio=filename,
                caption=f"🎵 {display_name}"
            )
        else:
            await client.send_video(
                chat_id=callback_query.message.chat.id,
                video=filename,
                caption=f"📹 {display_name}"
            )

        await status_msg.delete()

        # ഫയൽ ക്ലീനപ്പ്
        if os.path.exists(filename):
            os.remove(filename)

    except Exception as e:
        await status_msg.edit_text(f"❌ Download failed: {str(e)}")


if __name__ == "__main__":
    print("Bot is running...")
    app.run()
