import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request

BASE_DIR = Path(__file__).resolve().parent
for p in (str(BASE_DIR.parent), str(BASE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

load_dotenv(BASE_DIR / ".env")

from utils import DEFAULT_USER_AGENT, clean_url_str, create_robust_session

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

GIST_ID = (os.environ.get("GIST_ID") or "").strip()
GITHUB_TOKEN = (os.environ.get("GITHUB_TOKEN") or "").strip()
GIST_FILENAME = (os.environ.get("GIST_FILENAME") or "transmedia.json").strip()
GIST_API_URL = f"https://api.github.com/gists/{GIST_ID}" if GIST_ID else ""

GIST_HTTP = create_robust_session(
    {
        "Authorization": f"Bearer {GITHUB_TOKEN}" if GITHUB_TOKEN else "",
        "Accept": "application/vnd.github+json",
        "User-Agent": DEFAULT_USER_AGENT,
    }
)
CDN_HTTP = create_robust_session()

_token_cache = {"data": {}, "expires_at": 0.0}


def get_channel_headers(channel: str) -> dict:
    info = CHANNELS.get(channel, {})
    return {
        "User-Agent": DEFAULT_USER_AGENT,
        "Referer": info.get("referer", "https://20.detik.com/"),
        "Origin": info.get("origin", "https://20.detik.com"),
    }


def load_tokens() -> dict:
    now = time.time()
    if _token_cache["data"] and now < _token_cache["expires_at"]:
        return _token_cache["data"]

    if not GIST_ID or not GITHUB_TOKEN:
        return _token_cache["data"]

    try:
        res = GIST_HTTP.get(GIST_API_URL, timeout=10)
        if res.status_code == 200:
            content = res.json().get("files", {}).get(GIST_FILENAME, {}).get("content", "{}")
            data = json.loads(content)
            _token_cache["data"] = data if isinstance(data, dict) else {}
            _token_cache["expires_at"] = now + 900
    except Exception as e:
        print(f"[!] Error loading tokens from GitHub Gist: {e}")
    return _token_cache["data"]


def save_tokens(tokens: dict) -> None:
    if not GIST_ID or not GITHUB_TOKEN:
        return
    payload = {"files": {GIST_FILENAME: {"content": json.dumps(tokens, indent=2, ensure_ascii=False)}}}
    res = GIST_HTTP.patch(GIST_API_URL, json=payload, timeout=15)
    res.raise_for_status()
    _token_cache["expires_at"] = 0.0


@app.route("/")
def index():
    return "Proxy Transmedia Active (GitHub Gist Mode)! Access playlist via /playlist.m3u"


@app.route("/update_token", methods=["POST"])
def update_token():
    data = request.get_json(silent=True) or {}
    if "channel" not in data or "url" not in data:
        return jsonify({"error": "invalid payload"}), 400

    current_tokens = dict(load_tokens())
    current_tokens[data["channel"]] = {
        "url": clean_url_str(data["url"]),
        "cookies": data.get("cookies", {}),
    }
    try:
        save_tokens(current_tokens)
        return jsonify({"status": "success", "channel": data["channel"]})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/update_epg", methods=["POST"])
def update_epg():
    if "file" not in request.files:
        return jsonify({"error": "no file uploaded"}), 400
    epg_path = BASE_DIR / "epg.xml"
    tmp_path = BASE_DIR / "epg.xml.tmp"
    request.files["file"].save(tmp_path)
    os.replace(tmp_path, epg_path)
    return jsonify({"status": "success"})


@app.route("/epg.xml")
def get_epg():
    epg_path = BASE_DIR / "epg.xml"
    if epg_path.exists():
        return Response(epg_path.read_text(encoding="utf-8"), content_type="application/xml; charset=utf-8")
    return "EPG is not yet available", 404


@app.route("/playlist.m3u")
def get_master_playlist():
    scheme = request.headers.get("X-Forwarded-Proto") or request.scheme or "http"
    host_url = request.host
    epg_url = (
        "https://sulthanpamenan.github.io/IPTV_Master/epg.xml,"
        "https://sulthanpamenan.github.io/IPTV_Master/transmedia/epg_cnbc.xml"
    )
    lines = [f'#EXTM3U url-tvg="{epg_url}"']
    for key, info in CHANNELS.items():
        lines.append(f'#EXTINF:-1 tvg-id="{info["tvg_id"]}" tvg-name="{info["tvg_name"]}" tvg-logo="{info["logo"]}" group-title="{info["group"]}",{info["name"]}')
        lines.append(f"{scheme}://{host_url}/live/{key}")
    return Response("\n".join(lines) + "\n", content_type="audio/x-mpegurl; charset=utf-8")


def rewrite_m3u8_playlist(content: str, playlist_url: str, channel: str, scheme: str, host: str) -> str:
    base_url = playlist_url.rsplit("/", 1)[0] + "/"
    new_lines = []
    for line in content.splitlines():
        if line.startswith("#") or not line.strip():
            new_lines.append(line)
        else:
            full_url = line if line.startswith("http") else urljoin(base_url, line)
            new_lines.append(f"{scheme}://{host}/ts_proxy?channel={channel}&url={quote(full_url, safe='')}")
    return "\n".join(new_lines)


@app.route("/live/<channel>")
def stream_proxy(channel: str):
    if channel not in CHANNELS:
        return "Channel not found", 404

    cached_data = load_tokens().get(channel)
    m3u8_url = clean_url_str((cached_data or {}).get("url") or "")
    if not m3u8_url:
        return "Waiting for token. Please try again...", 503

    cookies = (cached_data or {}).get("cookies", {})
    headers = get_channel_headers(channel)

    try:
        res = CDN_HTTP.get(m3u8_url, headers=headers, cookies=cookies, timeout=10)
        if res.status_code in (401, 403):
            return "Token flow is freezing or blocking the CDN. Waiting for the next automatic update...", 503
        if res.status_code != 200:
            return f"Error CDN Transmedia: {res.status_code}", res.status_code

        scheme = request.headers.get("X-Forwarded-Proto") or request.scheme or "http"
        rewritten = rewrite_m3u8_playlist(res.text, m3u8_url, channel, scheme, request.host)
        return Response(rewritten, content_type="application/vnd.apple.mpegurl; charset=utf-8")
    except Exception as e:
        return f"Stream Proxy Error: {e}", 500


@app.route("/ts_proxy")
def ts_proxy():
    segment_url = request.args.get("url")
    channel = request.args.get("channel", "trans7")
    if not segment_url:
        return "Invalid segment URL", 400

    target_url = clean_url_str(unquote(segment_url))
    if not target_url:
        return "Invalid target URL", 400

    cached_data = load_tokens().get(channel, {})
    cookies = cached_data.get("cookies", {})
    headers = get_channel_headers(channel)
    scheme = request.headers.get("X-Forwarded-Proto") or request.scheme or "http"

    if ".m3u8" in target_url.lower():
        try:
            res = CDN_HTTP.get(target_url, headers=headers, cookies=cookies, timeout=10)
            if res.status_code != 200:
                return f"Error CDN: {res.status_code}", res.status_code
            rewritten = rewrite_m3u8_playlist(res.text, target_url, channel, scheme, request.host)
            return Response(rewritten, content_type="application/vnd.apple.mpegurl; charset=utf-8")
        except Exception as e:
            return f"Manifest Error: {e}", 500

    try:
        res = CDN_HTTP.get(target_url, headers=headers, cookies=cookies, stream=True, timeout=15)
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
