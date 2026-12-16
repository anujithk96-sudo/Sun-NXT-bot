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

# യൂസർ നൽകുന്ന URL, Season, Episode എന്നിവ സൂക്ഷിക്കാനുള്ള ഡിക്ഷണറി
USER_DATA = {}

# ഇവന്റ് ലൂപ്പ് സെറ്റ് ചെയ്യുന്നു
try:
    loop = asyncio.get_event_loop()
except RuntimeError:
    loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

# Pyrogram ക്ലയന്റ് initialization
app = Client(
    "sunnxt_downloader_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN
)


# ==============================================================================
# ടൈപ്പ് ചെയ്ത മെസ്സേജിൽ നിന്ന് URL, Season, Episode എന്നിവ എല്ലാ രീതിയിലും എടുക്കൽ
# ==============================================================================
def parse_user_input(text: str) -> dict:
    """
    സീസൺ ഉദാഹരണങ്ങൾ: S, S0, S01, S1, S2, Season 1, season
    എപ്പിസോഡ് ഉദാഹരണങ്ങൾ: E, Episode, Episode 10, E108, e10, ep 5
    """
    text = text.strip()

    # URL വേർതിരിച്ചെടുക്കുന്നു
    url_match = re.search(r"(https?://\S+)", text)
    url = url_match.group(1).strip() if url_match else ""

    # URL കഴിഞ്ഞുള്ള ഭാഗത്ത് നിന്ന് Season / Episode തിരയുന്നു
    remainder = text.replace(url, "", 1).strip() if url else text

    season_num = None
    episode_num = None

    # Season പാറ്റേൺ: S, S0, S01, S1, Season, Season 1 തുടങ്ങിയവ
    s_match = re.search(
        r"(?<![A-Za-z0-9_])(?:season|s)\s*0*(\d+)?(?![A-Za-z0-9_])",
        remainder,
        re.IGNORECASE,
    )
    if s_match:
        raw_s = s_match.group(1)
        if raw_s is None or raw_s == "" or int(raw_s) == 0:
            season_num = 1
        else:
            season_num = int(raw_s)

    # Episode പാറ്റേൺ: E, Episode, Episode 10, E108, ep 5 തുടങ്ങിയവ
    e_match = re.search(
        r"(?<![A-Za-z0-9_])(?:episode|ep|e)\s*0*(\d+)?(?![A-Za-z0-9_])",
        remainder,
        re.IGNORECASE,
    )
    if e_match:
        raw_e = e_match.group(1)
        if raw_e is None or raw_e == "" or int(raw_e) == 0:
            episode_num = 1
        else:
            episode_num = int(raw_e)

    return {
        "url": url,
        "season": season_num,
        "episode": episode_num,
    }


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
    S1 -> S01, S2 -> S02 എന്നിങ്ങനെയും E10 -> E10, E108 -> E108 എന്നിങ്ങനെയും ഫോർമാറ്റ് ചെയ്യുന്നു.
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
            parts.append(f"E{e_val:02d}" if e_val < 100 else f"E{e_val}")
        except (ValueError, IndexError):
            pass

    return "".join(parts)


def extract_show_and_episode_from_url(url: str) -> dict:
    """
    Sun NXT URL-ൽ നിന്ന് ഷോയുടെ പേരും എപ്പിസോഡ് നമ്പറും വേർതിരിച്ചെടുക്കുന്നു.
    """
    parsed = urlparse(url)
    segments = [seg for seg in parsed.path.split("/") if seg]

    show_slug = ""
    episode_slug = ""

    # Sun NXT URL example:
    # /suntv-malayalam-serial-kanyadaanam-nov-01-2026-episodeno1835-Nov01-2026/detail/...
    if parsed.netloc.lower().endswith("sunnxt.com") and segments:
        slug = segments[0]
        slug = re.sub(r"^suntv-(?:malayalam|tamil|telugu|kannada|hindi)-serial-", "", slug, flags=re.IGNORECASE)
        episode_match = re.search(r"episode(?:no)?[-_ ]*(\d+)", slug, re.IGNORECASE)
        episode_number = int(episode_match.group(1)) if episode_match else None
        show_slug = re.split(
            r"-(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)-\d{1,2}-\d{4}|-episode(?:no)?[-_ ]*\d+",
            slug,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]

    return {
        "show_name": _slug_to_dotted_title(show_slug),
        "episode_title": _slug_to_dotted_title(episode_slug),
        "episode_number": locals().get("episode_number"),
    }


def build_formatted_filename(url: str, info: dict, media_type: str, quality: str, manual_season=None, manual_episode=None) -> str:
    """
    സീരിയലിന്റെ ഒറിജിനൽ പേരിന് തൊട്ടുപിന്നാലെ S01E188 ചേർത്ത് ഫയൽ നെയിം ഉണ്ടാക്കുന്നു:
    ഉദാ: Kanyadaanam.E1835.720p.SNXT.WEB-DL
    """
    url_parts = extract_show_and_episode_from_url(url)

    show_name = url_parts["show_name"] or _slug_to_dotted_title(info.get("series") or info.get("title") or "Sun.NXT.Show")
    episode_title = url_parts["episode_title"] or _slug_to_dotted_title(info.get("episode") or "")

    season_num = manual_season if manual_season is not None else info.get("season_number")
    episode_num = manual_episode if manual_episode is not None else (info.get("episode_number") or url_parts.get("episode_number"))

    se_tag = _format_season_episode(season_num, episode_num)

    # ഷോയുടെ പേര് -> S01E188 -> എപ്പിസോഡ് പേര് -> ക്വാളിറ്റി/ടാഗ്
    name_chunks = [show_name]
    if se_tag:
        name_chunks.append(se_tag)
    if episode_title and episode_title.lower() != show_name.lower():
        name_chunks.append(episode_title)

    if media_type == "audio":
        name_chunks.extend(["MP3", "SNXT", "WEB-DL"])
    else:
        name_chunks.extend([f"{quality}p", "SNXT", "WEB-DL"])

    raw_base = ".".join(chunk for chunk in name_chunks if chunk)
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
        "👋 Hello! Welcome to Sun NXT Downloader Bot.\n\n"
        "Send any Sun NXT link (optionally with Season & Episode like `URL S1 E188`), and you can download it as MP3 Audio or Video!"
    )


# Sun NXT ലിങ്കുകൾ ഓട്ടോമാറ്റിക്കായി തിരിച്ചറിയുന്ന ഹാൻഡ്‌ലർ
@app.on_message(filters.text & filters.private & ~filters.command("start"))
async def get_link(client, message):
    raw_text = message.text.strip()
    parsed_input = parse_user_input(raw_text)
    url = parsed_input["url"]
    user_id = message.from_user.id

    # ലിങ്കിൽ sunnxt.com ഉണ്ടോ എന്ന് പരിശോധിക്കുന്നു
    if "sunnxt.com" in urlparse(url).netloc.lower():
        USER_DATA[user_id] = {
            "url": url,
            "season": parsed_input["season"],
            "episode": parsed_input["episode"],
        }
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🎵 Extract MP3 Audio (Recommended)", callback_data="dl|audio|mp3")
            ],
            [
                InlineKeyboardButton("📹 720p Video", callback_data="dl|video|720"),
                InlineKeyboardButton("📹 480p Video", callback_data="dl|video|480")
            ]
        ])
        se_preview = _format_season_episode(parsed_input["season"], parsed_input["episode"])
        info_line = f"\n📌 Detected: **{se_preview}**" if se_preview else ""
        await message.reply_text(
            f"📥 Sun NXT link detected!{info_line}\nPlease select your required format:",
            reply_markup=keyboard
        )
    else:
        await message.reply_text("❌ Please send a valid Sun NXT link.")


# ഡൗൺലോഡ് പ്രോസസ്സ് ഹാൻഡ്‌ലർ
@app.on_callback_query(filters.regex("^dl\|"))
async def download_media(client, callback_query: CallbackQuery):
    data_parts = callback_query.data.split("|")
    media_type = data_parts[1] # video അല്ലെങ്കിൽ audio
    quality = data_parts[2]

    user_id = callback_query.from_user.id
    saved = USER_DATA.get(user_id)
    url = saved.get("url") if saved else None
    manual_season = saved.get("season") if saved else None
    manual_episode = saved.get("episode") if saved else None

    if not url:
        await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
        return

    base_opts = {}
    if os.path.exists("cookies.txt"):
        base_opts['cookiefile'] = "cookies.txt"

    with yt_dlp.YoutubeDL(base_opts) as ydl_info:
        info = ydl_info.extract_info(url, download=False)

    formatted_base = build_formatted_filename(
        url=url,
        info=info,
        media_type=media_type,
        quality=quality,
        manual_season=manual_season,
        manual_episode=manual_episode,
    )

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
