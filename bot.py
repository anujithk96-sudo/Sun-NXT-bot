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

"""
Sun NXT - minimal extractor.
Returns only: mpd url, widevine keys, title  (movies, single episodes and full series).

Requires: aiohttp, pycryptodome, unidecode, titlecase, pywidevine (WvDecrypt)
"""
import re
import json
import base64
import asyncio
from base64 import b64encode

import aiohttp
import unidecode
import titlecase
from Crypto.Cipher import AES
from Crypto.Util import Padding
from pywidevine.decrypt.wvdecrypt import WvDecrypt

API = "https://api.sunnxt.com"
PWA_API = "https://pwaapi.sunnxt.com"
WV_UUID = "edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def clean_title(x: str) -> str:
    for a, b in ((" : ", " - "), (": ", " - "), (":", " - "), ("&", "and"),
                 ("+", ""), (";", ""), ("[", ""), ("]", ""), ("'", ""),
                 ("/", "-"), ("*", "x"), ("<", ""), (">", ""), ("|", ""),
                 ("~", ""), ("#", ""), ("%", ""), ("{", ""), ("}", ""),
                 (",", ""), ("?", "")):
        x = x.replace(a, b)
    return titlecase.titlecase(x)


def parse_url(url: str):
    """
    /detail/<show>                -> (show, None)
    /detail/<show>/0              -> (show, None)
    /detail/<show>/<episode>      -> (show, episode)
    """
    m = re.search(r"/detail/(\d+)(?:/(\d+))?", url)
    if not m:
        raise ValueError("Not a valid Sun NXT url")
    show, ep = m.group(1), m.group(2)
    if ep and int(ep) > 0:
        return show, ep
    return show, None


def extract_pssh(mpd_text: str) -> str:
    """Widevine PSSH from the manifest (falls back to any cenc:pssh)."""
    mpd_text = re.sub(r"<!--.*?-->", "", mpd_text, flags=re.DOTALL)
    blocks = re.findall(r"<ContentProtection\b.*?(?:</ContentProtection>|/>)",
                        mpd_text, flags=re.DOTALL | re.IGNORECASE)
    fallback = ""
    for b in blocks:
        m = re.search(r"<cenc:pssh[^>]*>\s*([^<\s]+)\s*</cenc:pssh>", b)
        if not m:
            continue
        if WV_UUID in b.lower():
            return m.group(1)
        fallback = fallback or m.group(1)
    return fallback


# --------------------------------------------------------------------------- #
# main class
# --------------------------------------------------------------------------- #
class SunNXT:
    def __init__(self, url, client_id, device_id, codec="HD", proxy=None):
        """
        client_id : Sun NXT clientKey
        device_id : device id (last 8 chars used for the AES secret)
        codec     : "HD" or "H265(4K)"
        proxy     : optional proxy url
        """
        self.show_id, self.episode_id = parse_url(url)
        self.codec = codec
        self.proxy = proxy or None

        secret = b"A3s68aORSgHs$71P"
        self.aes_secret = secret[-4:] + device_id[-8:].encode() + secret[:4]

        self.headers = {
            "user-agent": "okhttp/2.5.0",
            "clientKey": client_id,
            "X-myplex-platform": "AndroidTV",
            "ContentLanguage": "telugu",
            "Accept-Language": "en",
        }

    # ---------------- low level ---------------- #
    def _decrypt(self, data):
        cipher = AES.new(self.aes_secret, AES.MODE_CBC, iv=bytes(16))
        raw = Padding.unpad(cipher.decrypt(base64.b64decode(data)), 16)
        return json.loads(raw.decode())

    async def _get_json(self, url, params=None, headers=None):
        async with aiohttp.ClientSession() as s:
            async with s.get(url, params=params, headers=headers, proxy=self.proxy) as r:
                return await r.json()

    # ---------------- title ---------------- #
    async def get_title(self, content_id):
        res = await self._get_json(
            f"{PWA_API}/content/v3/contentDetail/{content_id}",
            params={"level": "devicemax", "fields": "contents,generalInfo"},
        )
        if not res.get("results"):
            raise Exception(f"No content found with id {content_id}")

        info = res["results"][0]["generalInfo"]
        content = res["results"][0]["content"]
        ctype = info.get("type")
        title = info.get("title") or ""

        if ctype == "vod":
            title = title.split("-")[0].strip()
            m = re.match(r".*Season (\d+).*", title)
            season = int(m.group(1)) if m else 1
            new_title = re.sub(r"Season \d+", "", title).strip() if m else title
            serial = content.get("serialNo")
            if serial not in (None, ""):
                name = "{} S{:02d}E{:02d}".format(new_title, season, int(serial))
            else:
                name = "{} {}".format(
                    new_title, (info.get("displayTitle") or "").split(" - ")[0].strip()
                ).strip()
        elif ctype == "movie":
            name = "{} ({})".format(title, (content.get("releaseDate") or "").split("-")[0])
        else:
            name = title

        return clean_title(unidecode.unidecode(name))

    # ---------------- mpd ---------------- #
    def _pick_mpd(self, sets):
        if self.codec == "H265(4K)":
            profiles = ["4k_dolby", "4k_atmos", "dolby", "High", "Medium", "Low"]
        else:
            profiles = ["dolby", "High", "Medium", "Low"]

        for cdn, fmt in (("akamai", "dash"), ("awscloudfront", "dash-cenc"),
                         (None, "dash"), (None, "dash-cenc")):
            for kind in ("streaming", "offline_download", "download"):
                for p in profiles:
                    for v in sets:
                        if (v.get("type") == kind and v.get("profile") == p
                                and (cdn is None or v.get("cdnType") == cdn)
                                and v.get("format") == fmt and v.get("link")):
                            return v["link"]

        for v in sets:  # any dash
            if str(v.get("format", "")).startswith("dash") and v.get("link"):
                return v["link"]
        return None

    async def get_mpd(self, content_id):
        res = await self._get_json(f"{API}/content/v3/media/{content_id}/",
                                   headers=self.headers)
        data = self._decrypt(res["response"])
        if data.get("status") != "SUCCESS":
            raise Exception("Sun NXT refused this title: "
                            + str(data.get("message") or data.get("error") or data.get("status")))

        sets = ((data["results"][0].get("videos") or {}).get("values")) or []
        mpd = self._pick_mpd(sets)
        if not mpd:
            raise Exception("No DASH stream available (geo-blocked, subscription needed, "
                            "or this is a show id - pass an episode / use series mode)")
        return mpd

    # ---------------- keys ---------------- #
    async def _fetch_pssh(self, mpd_url):
        async with aiohttp.ClientSession() as s:
            async with s.get(mpd_url, headers={"User-Agent": "KAIOS/2.0"}, proxy=self.proxy) as r:
                text = await r.text()
        pssh = extract_pssh(text)
        if not pssh:
            raise Exception("PSSH not found in MPD")
        return pssh

    async def get_keys(self, content_id, mpd_url):
        pssh = await self._fetch_pssh(mpd_url)
        wv = WvDecrypt(pssh)
        challenge = wv.get_challenge()

        lic_url = f"{API}/licenseproxy/v3/modularLicense/?content_id={content_id}"
        async with aiohttp.ClientSession() as s:
            async with s.post(lic_url, data=challenge, headers=self.headers,
                              timeout=aiohttp.ClientTimeout(total=10),
                              proxy=self.proxy) as r:
                lic = await r.read()

        wv.update_license(b64encode(lic))
        return [f"{k.kid.hex()}:{k.key.hex()}" for k in wv.start_process() if k.type == "CONTENT"]

    # ---------------- single (movie / episode) ---------------- #
    async def get_stream(self, content_id=None):
        """-> {"title": str, "mpd": str, "keys": ["kid:key", ...]}"""
        cid = str(content_id or self.episode_id or self.show_id)
        title = await self.get_title(cid)
        mpd = await self.get_mpd(cid)
        keys = await self.get_keys(cid, mpd)
        return {"title": title, "mpd": mpd, "keys": keys}

    # ---------------- series ---------------- #
    async def get_series(self, show_id=None):
        """-> (series_title, [{'sno','number','contentId','name'}, ...])"""
        show_id = show_id or self.show_id
        res = await self._get_json(
            f"{PWA_API}/content/v3/vods/GID_{show_id}",
            params={"level": "devicemax", "fields": "contents,generalInfo"},
        )
        eps, series_title, season, year = [], "", 0, ""
        try:
            for e in res["results"]:
                c = e["content"]
                number = 1 if c.get("serialNo") in (None, "") else int(c["serialNo"])
                if season == 0:
                    season = c.get("seasonNo") or 1
                    year = (c.get("releaseDate") or "").split("-")[0]
                if not series_title:
                    series_title = (e.get("title") or "").rsplit("-", 1)[0].strip()
                eps.append({
                    "sno": season,
                    "number": number,
                    "contentId": e.get("_id"),
                    "name": f"{series_title} S{str(season).zfill(2)}E{str(number).zfill(2)}"
                            + (f" ({year})" if year else ""),
                })
        except Exception:
            raise Exception("Error fetching episode data")
        return series_title, eps

    async def get_series_streams(self, from_ep=None, to_ep=None):
        """
        Mpd/keys/title for every episode (or only from_ep..to_ep by episode number).
        -> [{"title","mpd","keys","number","id"}, ...]   (failed episodes get an "error" key)
        """
        _, eps = await self.get_series()
        out = []
        for ep in sorted(eps, key=lambda x: x["number"]):
            if from_ep is not None and ep["number"] < from_ep:
                continue
            if to_ep is not None and ep["number"] > to_ep:
                continue
            try:
                data = await self.get_stream(ep["contentId"])
                data.update(number=ep["number"], id=ep["contentId"])
            except Exception as e:
                data = {"title": ep["name"], "number": ep["number"],
                        "id": ep["contentId"], "error": str(e)}
            out.append(data)
        return out

    # ---------------- auto ---------------- #
    async def get(self, from_ep=None, to_ep=None):
        """
        Episode / movie link  -> single dict
        Show link             -> list of dicts (one per episode)
        """
        if self.episode_id:
            return await self.get_stream(self.episode_id)
        try:
            return await self.get_stream(self.show_id)          # movie
        except Exception:
            return await self.get_series_streams(from_ep, to_ep)  # show


# --------------------------------------------------------------------------- #
# example
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    async def main():
        sxt = SunNXT(
            url="https://www.sunnxt.com/detail/12345/67890",
            client_id="YOUR_CLIENT_KEY",
            device_id="YOUR_DEVICE_ID",
        )
        result = await sxt.get()          # movie / episode -> dict, show -> list
        print(json.dumps(result, indent=2))

        # series, only episodes 1-5:
        # print(await sxt.get_series_streams(1, 5))

    asyncio.run(main())
