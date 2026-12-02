import logging
import os
import re
import time
import asyncio
import yt_dlp
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

API_ID = os.environ.get("API_ID")
API_HASH = os.environ.get("API_HASH")
BOT_TOKEN = os.environ.get("BOT_TOKEN")

USER_URLS = {}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Referer": "https://www.manoramamax.com/",
    "Origin": "https://www.manoramamax.com",
}

try:
    loop = asyncio.get_event_loop()
except RuntimeError:
    loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

app = Client(
    "manoramamax_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN
)


def get_progress_hook(client, message):
    last_update_time = 0

    def progress_hook(d):
        nonlocal last_update_time
        if d.get("status") == "downloading":
            current_time = time.time()
            if current_time - last_update_time > 3:
                percentage = re.sub(r"\x1b\[[0-9;]*m", "", str(d.get("_percent_str", "0%"))).strip()
                speed = re.sub(r"\x1b\[[0-9;]*m", "", str(d.get("_speed_str", "N/A"))).strip()
                eta = re.sub(r"\x1b\[[0-9;]*m", "", str(d.get("_eta_str", "N/A"))).strip()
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


def build_ydl_opts(base_opts: dict) -> dict:
    opts = dict(base_opts)
    opts["http_headers"] = DEFAULT_HEADERS
    opts["nocheckcertificate"] = True
    if os.path.exists("cookies.txt"):
        opts["cookiefile"] = "cookies.txt"
    return opts


@app.on_message(filters.command("start") & filters.private)
async def start_command(client, message):
    await message.reply_text(
        "👋 Hello! Welcome to ManoramaMAX Downloader Bot.\n\n"
        "Send a ManoramaMAX link or a direct `.m3u8` / `.mpd` stream link to download MP3 Audio or Video!"
    )


@app.on_message(filters.text & filters.private & ~filters.command("start"))
async def get_link(client, message):
    url = message.text.strip()
    user_id = message.from_user.id

    is_supported_link = (
        "manoramamax.com" in url
        or ".m3u8" in url.lower()
        or ".mpd" in url.lower()
    )

    if is_supported_link:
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
        await message.reply_text(
            "📥 Link detected! Please select your required format:",
            reply_markup=keyboard
        )
    else:
        await message.reply_text("❌ Please send a valid ManoramaMAX link or `.m3u8` stream link.")


@app.on_callback_query(filters.regex(r"^dl\|"))
async def download_media(client, callback_query: CallbackQuery):
    data_parts = callback_query.data.split("|")
    media_type = data_parts[1]
    quality = data_parts[2]

    user_id = callback_query.from_user.id
    url = USER_URLS.get(user_id)

    if not url:
        await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
        return

    if media_type == "audio":
        status_msg = await callback_query.message.edit_text("🎵 Extracting MP3 audio... Please wait...")
        raw_opts = {
            "format": "bestaudio/best",
            "outtmpl": "downloads/%(title)s.%(ext)s",
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }],
            "progress_hooks": [get_progress_hook(client, status_msg)],
        }
    else:
        status_msg = await callback_query.message.edit_text(f"📥 Downloading {quality}p video... Please wait...")
        raw_opts = {
            "format": f"bestvideo[height<={quality}]+bestaudio/best[height<={quality}]/best",
            "outtmpl": "downloads/%(title)s.%(ext)s",
            "progress_hooks": [get_progress_hook(client, status_msg)],
        }

    ydl_opts = build_ydl_opts(raw_opts)
    filename = None

    try:
        os.makedirs("downloads", exist_ok=True)

        def run_ydl():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                prepared = ydl.prepare_filename(info)
                if media_type == "audio":
                    prepared = os.path.splitext(prepared)[0] + ".mp3"
                return prepared

        filename = await asyncio.to_thread(run_ydl)

        if not filename or not os.path.exists(filename):
            raise RuntimeError("Output file was not created.")

        await status_msg.edit_text("📤 Uploading to Telegram...")

        if media_type == "audio":
            await client.send_audio(
                chat_id=callback_query.message.chat.id,
                audio=filename,
                caption="🎵 Here is your ManoramaMAX MP3 Audio!"
            )
        else:
            await client.send_video(
                chat_id=callback_query.message.chat.id,
                video=filename,
                caption=f"📹 Here is your ManoramaMAX Video ({quality}p)!"
            )

        await status_msg.delete()

    except Exception as e:
        err_text = str(e)
        if "Unsupported URL" in err_text:
            err_text = (
                "Unsupported URL: yt-dlp does not have a direct extractor for this ManoramaMAX page URL. "
                "Try passing a direct `.m3u8` stream URL with valid cookies/headers."
            )
        await status_msg.edit_text(f"❌ Download failed: {err_text}")
    finally:
        if filename and os.path.exists(filename):
            try:
                os.remove(filename)
            except OSError:
                pass


if __name__ == "__main__":
    print("Bot is running...")
    app.run()
