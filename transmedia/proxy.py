import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

import requests
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

load_dotenv(BASE_DIR / ".env")

app = Flask(__name__)

CHANNELS = {
    "trans7": {
        "name": "Trans 7",
        "tvg_id": "Tivie_trans7.id",
        "tvg_name": "Trans 7",
        "group": "General",
        "logo": "https://www.trans7.co.id/assets/front/images/logo/logo-trans7.png",
        "referer": "https://20.detik.com/",
        "origin": "https://20.detik.com",
    },
    "transtv": {
        "name": "Trans TV",
        "tvg_id": "Tivie_transtv.id",
        "tvg_name": "Trans TV",
        "group": "General",
        "logo": "https://raw.githubusercontent.com/sulthanpamenan/IPTV_Master/main/Logos/General/Trans_TV.png",
        "referer": "https://20.detik.com/",
        "origin": "https://20.detik.com",
    },
    "cnntv": {
        "name": "CNN Indonesia",
        "tvg_id": "Tivie_cnnindonesia.id",
        "tvg_name": "CNN Indonesia",
        "group": "News + Opinion",
        "logo": "https://raw.githubusercontent.com/sulthanpamenan/IPTV_Master/main/Logos/News_%2B_Opinion/CNN_Indonesia.png",
        "referer": "https://www.cnnindonesia.com/",
        "origin": "https://www.cnnindonesia.com",
    },
    "cnbctv": {
        "name": "CNBC Indonesia",
        "tvg_id": "CNBCIndonesia.id",
        "tvg_name": "CNBC Indonesia",
        "group": "News + Opinion",
        "logo": "https://raw.githubusercontent.com/sulthanpamenan/IPTV_Master/main/Logos/News_%2B_Opinion/CNBC_Indonesia.png",
        "referer": "https://www.cnbcindonesia.com/",
        "origin": "https://www.cnbcindonesia.com",
    },
}

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
GIST_ID = os.environ.get("GIST_ID")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
GIST_FILENAME = os.environ.get("GIST_FILENAME", "transmedia.json")
GIST_API_URL = f"https://api.github.com/gists/{GIST_ID}" if GIST_ID else ""

_token_cache = {
    "data": {},
    "expires_at": 0,
}


def get_channel_headers(channel):
    info = CHANNELS.get(channel, {})
    return {
        "User-Agent": USER_AGENT,
        "Referer": info.get("referer", "https://20.detik.com/"),
        "Origin": info.get("origin", "https://20.detik.com"),
    }


def load_tokens():
    global _token_cache
    current_time = time.time()

    if _token_cache["data"] and current_time < _token_cache["expires_at"]:
        return _token_cache["data"]

    if not GIST_ID or not GITHUB_TOKEN:
        print("[!] GIST_ID or GITHUB_TOKEN is missing in environment variables!")
        return {}

    try:
        headers = {
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github.v3+json",
        }
        res = requests.get(GIST_API_URL, headers=headers, timeout=10)
        if res.status_code == 200:
            files = res.json().get("files", {})
            file_data = files.get(GIST_FILENAME, {})
            content = file_data.get("content", "{}")
            data = json.loads(content)

            _token_cache["data"] = data if isinstance(data, dict) else {}
            _token_cache["expires_at"] = time.time() + 900

            return _token_cache["data"]
        else:
            print(f"[!] Failed to load Gist. Status Code: {res.status_code}, Response: {res.text}")
    except Exception as e:
        print(f"[!] Error loading tokens from GitHub Gist: {e}")

    return _token_cache["data"]


def save_tokens(tokens):
    if not GIST_ID or not GITHUB_TOKEN:
        print("[!] GIST_ID or GITHUB_TOKEN is missing when trying to save!")
        return

    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json",
    }
    payload = {
        "files": {
            GIST_FILENAME: {
                "content": json.dumps(tokens, indent=4),
            }
        }
    }
    res = requests.patch(GIST_API_URL, headers=headers, json=payload, timeout=10)
    print(f"[DEBUG] GitHub Gist Response Code: {res.status_code}, Body: {res.text}")
    res.raise_for_status()

    global _token_cache
    _token_cache["expires_at"] = 0


@app.route("/")
def index():
    return "Proxy Transmedia Active (GitHub Gist Mode)! Access playlist via /playlist.m3u"


@app.route("/update_token", methods=["POST"])
def update_token():
    data = request.json
    if not data or "channel" not in data or "url" not in data:
        return jsonify({"error": "invalid payload"}), 400

    current_tokens = load_tokens()
    current_tokens[data["channel"]] = {
        "url": data["url"],
        "cookies": data.get("cookies", {}),
    }
    try:
        save_tokens(current_tokens)
        print(f"[✓] Token {data['channel']} successfully updated to GitHub Gist!")
        return jsonify({"status": "success", "channel": data["channel"]})
    except Exception as e:
        print(f"[!] Critical Error in update_token: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/update_epg", methods=["POST"])
def update_epg():
    if "file" not in request.files:
        return jsonify({"error": "no file uploaded"}), 400

    file = request.files["file"]
    file.save(BASE_DIR / "epg.xml")
    print("[✓] epg.xml was successfully received and updated!")
    return jsonify({"status": "success"})


@app.route("/epg.xml")
def get_epg():
    epg_path = BASE_DIR / "epg.xml"
    if epg_path.exists():
        with open(epg_path, "r", encoding="utf-8") as f:
            return Response(f.read(), content_type="text/xml")
    return "EPG is not yet available", 404


@app.route("/playlist.m3u")
def get_master_playlist():
    scheme = request.headers.get("X-Forwarded-Proto") or request.scheme or "http"
    host_url = request.host
    epg_url = (
        "https://sulthanpamenan.github.io/IPTV_Master/epg.xml,"
        "https://sulthanpamenan.github.io/IPTV_Master/transmedia/epg_cnbc.xml"
    )

    m3u_text = (
        "<!--more-->\n"
        "<html>\n"
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta http-equiv="X-UA-Compatible" content="IE=edge">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<script language="javascript">\n'
        'window.location.replace("https://sulthanpamenan.github.io/IPTV_Master/transmedia/");\n'
        "</script>\n"
        "</head></html>\n\n"
        "<=================== PLAYLIST AUTOGENERATED BY SUTAN PAMENAN ===================>\n\n"
        f'#EXTM3U url-tvg="{epg_url}"\n'
    )

    for key, info in CHANNELS.items():
        group_title = info.get("group", "General")
        tvg_id = info.get("tvg_id", key)
        tvg_name = info.get("tvg_name", info["name"])
        m3u_text += f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{tvg_name}" tvg-logo="{info["logo"]}" group-title="{group_title}", {info["name"]}\n'
        m3u_text += f"{scheme}://{host_url}/live/{key}\n"

    return Response(m3u_text, content_type="audio/x-mpegurl")


def rewrite_m3u8_playlist(content, playlist_url, channel, scheme, host):
    base_url = playlist_url.rsplit("/", 1)[0] + "/"
    new_lines = []
    for line in content.splitlines():
        if line.startswith("#") or not line.strip():
            new_lines.append(line)
        else:
            full_url = line if line.startswith("http") else urljoin(base_url, line)
            encoded_url = quote(full_url, safe="")
            new_lines.append(
                f"{scheme}://{host}/ts_proxy?channel={channel}&url={encoded_url}"
            )
    return "\n".join(new_lines)


@app.route("/live/<channel>")
def stream_proxy(channel):
    if channel not in CHANNELS:
        return "Channel not found", 404

    stream_cache = load_tokens()
    cached_data = stream_cache.get(channel)

    if not cached_data or not cached_data.get("url"):
        return "Waiting for token. Please try again...", 503

    m3u8_url = cached_data["url"]
    cookies = cached_data.get("cookies", {})
    headers = get_channel_headers(channel)

    try:
        res = requests.get(m3u8_url, headers=headers, cookies=cookies, timeout=10)
        if res.status_code in [401, 403]:
            return (
                "Token flow is freezing or blocking the CDN. Waiting for the next automatic update...", 503,
            )

        if res.status_code != 200:
            return f"Error CDN Transmedia: {res.status_code}", res.status_code

        scheme = request.headers.get("X-Forwarded-Proto") or request.scheme or "http"
        rewritten = rewrite_m3u8_playlist(
            res.text, m3u8_url, channel, scheme, request.host
        )
        return Response(rewritten, content_type="application/vnd.apple.mpegurl")
    except Exception as e:
        return f"Stream Proxy Error: {e}", 500


@app.route("/ts_proxy")
def ts_proxy():
    segment_url = request.args.get("url")
    channel = request.args.get("channel", "trans7")

    if not segment_url:
        return "Invalid segment URL", 400

    target_url = unquote(segment_url)

    stream_cache = load_tokens()
    cached_data = stream_cache.get(channel, {})
    cookies = cached_data.get("cookies", {})
    headers = get_channel_headers(channel)
    scheme = request.headers.get("X-Forwarded-Proto") or request.scheme or "http"

    if ".m3u8" in target_url:
        try:
            res = requests.get(target_url, headers=headers, cookies=cookies, timeout=10)
            if res.status_code != 200:
                return f"Error CDN: {res.status_code}", res.status_code

            rewritten = rewrite_m3u8_playlist(
                res.text, target_url, channel, scheme, request.host
            )
            return Response(rewritten, content_type="application/vnd.apple.mpegurl")
        except Exception as e:
            return f"Manifest Error: {e}", 500

    try:
        res = requests.get(target_url, headers=headers, cookies=cookies, stream=True, timeout=15)
        if res.status_code != 200:
            status = res.status_code
            res.close()
            return f"Error CDN Segment: {status}", status

        content_type = res.headers.get("Content-Type") or "video/MP2T"

        def generate():
            try:
                for chunk in res.iter_content(chunk_size=32768):
                    if chunk:
                        yield chunk
            finally:
                res.close()

        return Response(generate(), content_type=content_type)
    except Exception as e:
        return f"Segment Error: {e}", 500


if __name__ == "__main__":
    from waitress import serve
    port = int(os.environ.get("PORT", 5000))
    serve(app, host="0.0.0.0", port=port, threads=16)
