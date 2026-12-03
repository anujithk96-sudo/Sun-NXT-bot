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

# Pyrogram ക്라이ന്റിന്റെ initialization
app = Client(
    "jiohotstar_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN
)


# ==============================================================================
# ഡൈനാമിക് ഫയൽ നെയിം & സീസൺ/എപ്പിസോഡ് ബിൽഡർ
# ==============================================================================

def _slug_to_dotted_title(slug: str) -> str:
    if not slug:
        return ""
    words = [w for w in re.split(r"[-_\s]+", slug.strip()) if w]
    return ".".join(w.capitalize() for w in words)


def _format_season_episode(season_num, episode_num) -> str:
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


def _valid_number(value):
    """Metadata value integer ആണെങ്കിൽ മാത്രം സ്വീകരിക്കുക."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 and value.is_integer() else None
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(r"\d+", value):
            return int(value)
    return None


def _find_number_in_metadata(data, keys):
    """
    yt-dlp / Hotstar metadata-യിലെ വിവിധ field പേരുകൾ പരിശോധിക്കുന്നു.
    Nested metadata ആണെങ്കിലും തിരയുന്നു.
    """
    if isinstance(data, dict):
        for key in keys:
            if key in data:
                number = _valid_number(data.get(key))
                if number is not None:
                    return number
        for value in data.values():
            found = _find_number_in_metadata(value, keys)
            if found is not None:
                return found
    elif isinstance(data, (list, tuple)):
        for value in data:
            found = _find_number_in_metadata(value, keys)
            if found is not None:
                return found
    return None


def fetch_season_episode_details(url: str, info: dict) -> tuple:
    """
    ആദ്യം yt-dlp നൽകുന്ന standard fields; തുടർന്ന് Hotstar-ന്റെ
    seasonNo / episodeNo പോലുള്ള metadata fields; അവസാനം title-ൽ
    വ്യക്തമായി രേഖപ്പെടുത്തിയിരിക്കുന്ന നമ്പറുകൾ മാത്രം.
    നമ്പർ ഊഹിച്ച് സൃഷ്ടിക്കില്ല.
    """
    season_keys = ("season_number", "seasonNo", "season_num", "seasonNumber")
    episode_keys = ("episode_number", "episodeNo", "episode_num", "episodeNumber")

    season_num = _find_number_in_metadata(info, season_keys)
    episode_num = _find_number_in_metadata(info, episode_keys)

    # Standard title / description-ൽ വ്യക്തമായ Season, Episode pattern.
    text_parts = []
    for key in ("title", "episode", "description", "alt_title", "display_id"):
        value = info.get(key) if isinstance(info, dict) else None
        if isinstance(value, str):
            text_parts.append(value)
    combined_text = " ".join(text_parts)

    # S01E05, S1 E488 പോലുള്ള combined pattern.
    combined = re.search(
        r"\bS(?:eason)?\s*0*(\d+)\s*[-._ ]*E(?:p(?:isode)?)?\s*0*(\d+)\b",
        combined_text,
        re.IGNORECASE
    )
    if combined:
        if season_num is None:
            season_num = int(combined.group(1))
        if episode_num is None:
            episode_num = int(combined.group(2))

    if season_num is None:
        match = re.search(r"\bseason\s*0*(\d+)\b", combined_text, re.IGNORECASE)
        if match:
            season_num = int(match.group(1))

    if episode_num is None:
        # "Episode 488", "Ep. 5", "E-1200" എന്നീ വ്യക്തമായ രൂപങ്ങൾ.
        match = re.search(
            r"\b(?:episode|ep\.?|e)\s*[-:#.]?\s*0*(\d+)\b",
            combined_text,
            re.IGNORECASE
        )
        if match:
            episode_num = int(match.group(1))

    return season_num, episode_num


def build_formatted_filename(url: str, info: dict, media_type: str, quality: str) -> str:
    url_parts = extract_show_and_episode_from_url(url)

    show_name = url_parts["show_name"] or _slug_to_dotted_title(
        info.get("series") or info.get("title") or "Hotstar.Show"
    )
    episode_title = url_parts["episode_title"] or _slug_to_dotted_title(info.get("episode") or "")

    season_num, episode_num = fetch_season_episode_details(url, info)
    se_tag = _format_season_episode(season_num, episode_num)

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


# /start കമാൻഡ്
@app.on_message(filters.command("start") & filters.private)
async def start_command(client, message):
    await message.reply_text(
        "👋 Hello! Welcome to JioHotstar Downloader Bot.\n\n"
        "Send any JioHotstar link, and you can download it as MP3 Audio or Video!"
    )


# Hotstar ലിങ്കുകൾ ഓട്ടോമാറ്റിക്കായി തിരിച്ചറിയുന്ന ഹാൻഡ്‌ലർ
@app.on_message(filters.text & filters.private & ~filters.command("start"))
async def get_link(client, message):
    url = message.text.strip()
    user_id = message.from_user.id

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
    media_type = data_parts[1]
    quality = data_parts[2]

    user_id = callback_query.from_user.id
    url = USER_URLS.get(user_id)

    if not url:
        await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
        return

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

        if os.path.exists(filename):
            os.remove(filename)

    except Exception as e:
        await status_msg.edit_text(f"❌ Download failed: {str(e)}")


if __name__ == "__main__":
    print("Bot is running...")
    app.run()
