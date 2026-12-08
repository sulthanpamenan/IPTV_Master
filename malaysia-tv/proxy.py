import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urljoin

import requests
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

load_dotenv(BASE_DIR / ".env")

from channels import CHANNELS

app = Flask(__name__)

HOST = os.environ.get("PROXY_HOST", "0.0.0.0")
PORT = int(os.environ.get("PROXY_PORT", "5001"))

GIST_ID = (
    os.environ.get("GIST_ID") or os.environ.get("GIST_MALAYSIA_TV") or ""
).strip()
GIST_RAW_URL = (
    os.environ.get("MALAYSIA_TV_GIST_RAW")
    or (
        f"https://gist.githubusercontent.com/sulthanpamenan/{GIST_ID}/raw/malaysia_tv.json"
        if GIST_ID
        else ""
    )
).strip()

CACHE_TTL_SEC = int(os.environ.get("CACHE_TTL_SEC", "90"))
CONNECT_TIMEOUT = float(os.environ.get("CONNECT_TIMEOUT", "3.5"))
READ_TIMEOUT = float(os.environ.get("READ_TIMEOUT", "12.0"))
CHUNK_SIZE = int(os.environ.get("STREAM_CHUNK_SIZE", "65536"))

CACHE_FILE = BASE_DIR / ".cache_malaysia_tv.json"

_lock = threading.Lock()
_refresh_lock = threading.Lock()
_refresh_inflight = False
_cache_data: dict = {}
_last_fetch_ts: float = 0.0

DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"


def _build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=1,
        connect=1,
        read=1,
        backoff_factor=0.15,
        status_forcelist=(429, 502, 503, 504),
        allowed_methods=("GET", "HEAD"),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(
        pool_connections=24,
        pool_maxsize=36,
        max_retries=retry,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


HTTP = _build_session()


def _load_disk_cache() -> dict:
    try:
        if CACHE_FILE.exists():
            raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception:
        pass
    return {}


def _save_disk_cache(data: dict) -> None:
    try:
        CACHE_FILE.write_text(
            json.dumps(data, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass


def _fetch_remote_tokens() -> dict:
    if not GIST_RAW_URL:
        raise ValueError("GIST_ID / MALAYSIA_TV_GIST_RAW has not been configured")
    with HTTP.get(
        GIST_RAW_URL,
        params={"t": int(time.time())},
        timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
    ) as resp:
        resp.raise_for_status()
        data = resp.json()
    if not isinstance(data, dict) or not data:
        raise ValueError("Gist data is empty or invalid")
    _save_disk_cache(data)
    return data


def _background_refresh() -> None:
    global _cache_data, _last_fetch_ts, _refresh_inflight
    try:
        fresh = _fetch_remote_tokens()
        with _lock:
            _cache_data = fresh
            _last_fetch_ts = time.time()
    except Exception as exc:
        print(f"[CACHE] Background refresh failed: {exc}")
    finally:
        with _lock:
            _refresh_inflight = False


def get_tokens(force_refresh: bool = False) -> dict:
    global _cache_data, _last_fetch_ts, _refresh_inflight

    now = time.time()
    with _lock:
        if not _cache_data:
            disk = _load_disk_cache()
            if disk:
                _cache_data = disk

        age = now - _last_fetch_ts
        has_data = bool(_cache_data)
        is_stale = (age >= CACHE_TTL_SEC) or force_refresh

        if has_data and is_stale and not _refresh_inflight:
            _refresh_inflight = True
            threading.Thread(target=_background_refresh, daemon=True).start()
            return dict(_cache_data)

        if has_data and not force_refresh:
            return dict(_cache_data)

    with _refresh_lock:
        with _lock:
            if not force_refresh and _cache_data and (time.time() - _last_fetch_ts) < CACHE_TTL_SEC:
                return dict(_cache_data)
        try:
            fresh = _fetch_remote_tokens()
            with _lock:
                _cache_data = fresh
                _last_fetch_ts = time.time()
            return dict(fresh)
        except Exception as exc:
            print(f"[CACHE] Synchronous fetch failed: {exc}")
            with _lock:
                if _cache_data:
                    return dict(_cache_data)
            return {}


def _channel_headers(entry: dict) -> dict:
    hdrs = dict(entry.get("headers") or {})
    return {
        "User-Agent": hdrs.get("User-Agent", DEFAULT_UA),
        "Origin": hdrs.get("Origin", "https://malaysia-tv.net"),
        "Referer": hdrs.get("Referer", "https://malaysia-tv.net/"),
        "Accept": "*/*",
        "Connection": "keep-alive",
    }


def _rewrite_m3u8(content: str, base_url: str, ch_name: str) -> str:
    host_prefix = request.host_url.rstrip("/")
    encoded_ch = quote(ch_name, safe="")
    out_lines = []

    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            out_lines.append(line)
            continue

        if stripped.startswith("#") and 'URI="' in stripped:
            def _repl_uri(match):
                raw_uri = match.group(1)
                abs_uri = urljoin(base_url, raw_uri)
                proxied = f"{host_prefix}/seg?ch={encoded_ch}&url={quote(abs_uri, safe='')}"
                return f'URI="{proxied}"'

            line = re.sub(r'URI="([^"]+)"', _repl_uri, line)
            out_lines.append(line)
            continue

        if stripped.startswith("#"):
            out_lines.append(line)
            continue

        abs_url = urljoin(base_url, stripped)
        if ".m3u8" in abs_url.split("?")[0]:
            proxied = f"{host_prefix}/sub?ch={encoded_ch}&url={quote(abs_url, safe='')}"
        else:
            proxied = f"{host_prefix}/seg?ch={encoded_ch}&url={quote(abs_url, safe='')}"
        out_lines.append(proxied)

    return "\n".join(out_lines) + "\n"


def _serve_m3u8(target_url: str, ch_name: str, headers: dict):
    try:
        with HTTP.get(
            target_url,
            headers=headers,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        ) as resp:
            status_code = resp.status_code
            text_body = resp.text if status_code == 200 else ""

        if status_code in (401, 403):
            tokens = get_tokens(force_refresh=True)
            refreshed_url = tokens.get(ch_name, {}).get("m3u8")
            if refreshed_url and refreshed_url != target_url:
                with HTTP.get(
                    refreshed_url,
                    headers=headers,
                    timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                ) as resp2:
                    status_code = resp2.status_code
                    text_body = resp2.text if status_code == 200 else ""
                    target_url = refreshed_url

        if status_code != 200:
            return Response(
                f"Upstream error {status_code}",
                status=502,
                mimetype="text/plain",
            )

        rewritten = _rewrite_m3u8(text_body, target_url, ch_name)
        return Response(
            rewritten,
            status=200,
            mimetype="application/vnd.apple.mpegurl",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Access-Control-Allow-Origin": "*",
            },
        )
    except requests.RequestException as exc:
        return Response(
            f"Playlist proxy error: {exc}",
            status=502,
            mimetype="text/plain",
        )


@app.route("/health")
def health():
    tokens = get_tokens()
    return jsonify({
        "status": "ok",
        "channels_with_token": len(tokens),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


@app.route("/playlist.m3u")
def playlist():
    host_prefix = request.host_url.rstrip("/")
    lines = ["#EXTM3U"]
    for ch in CHANNELS:
        ch_name = ch["name"]
        encoded_name = quote(ch_name, safe="")
        stream_url = f"{host_prefix}/live?ch={encoded_name}"

        attrs = [
            f'tvg-id="{ch["tvg_id"]}" tvg-name="{ch_name}" tvg-logo="{ch["logo"]}" group-title="{ch["group"]}"',
        ]
        if ch.get("type") == "radio":
            attrs.append('radio="true"')

        lines.append(f'#EXTINF:-1 {" ".join(attrs)},{ch_name}')
        if ch.get("type") != "radio":
            lines.append("#KODIPROP:inputstream=inputstream.ffmpegdirect")
            lines.append("#KODIPROP:inputstream.ffmpegdirect.is_realtime_stream=true")
        lines.append(stream_url)

    return Response(
        "\n".join(lines) + "\n",
        mimetype="application/x-mpegurl",
        headers={"Content-Disposition": 'inline; filename="malaysia_tv.m3u"'},
    )


@app.route("/live")
def live():
    ch_name = request.args.get("ch", "").strip()
    if not ch_name:
        return Response("Parameter 'ch' is required", status=400, mimetype="text/plain")

    tokens = get_tokens()
    entry = tokens.get(ch_name)
    if not entry or not entry.get("m3u8"):
        tokens = get_tokens(force_refresh=True)
        entry = tokens.get(ch_name)

    if not entry or not entry.get("m3u8"):
        return Response(
            f"Stream not yet available for '{ch_name}'",
            status=404,
            mimetype="text/plain",
        )

    now_ts = int(time.time())
    expires_ts = int(entry.get("expires") or 0)
    if expires_ts and (expires_ts - now_ts) < 120:
        refreshed = get_tokens(force_refresh=True)
        if refreshed.get(ch_name, {}).get("m3u8"):
            entry = refreshed[ch_name]

    return _serve_m3u8(entry["m3u8"], ch_name, _channel_headers(entry))


@app.route("/sub")
def sub_manifest():
    ch_name = request.args.get("ch", "").strip()
    target_url = request.args.get("url", "").strip()
    if not ch_name or not target_url:
        return Response("The parameters 'ch' and 'url' are required", status=400, mimetype="text/plain")

    tokens = get_tokens()
    entry = tokens.get(ch_name, {})
    return _serve_m3u8(target_url, ch_name, _channel_headers(entry))


@app.route("/seg")
def seg_proxy():
    ch_name = request.args.get("ch", "").strip()
    target_url = request.args.get("url", "").strip()
    if not ch_name or not target_url:
        return Response("The parameters 'ch' and 'url' are required", status=400, mimetype="text/plain")

    tokens = get_tokens()
    entry = tokens.get(ch_name, {})
    headers = _channel_headers(entry)

    try:
        upstream = HTTP.get(
            target_url,
            headers=headers,
            stream=True,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
    except requests.RequestException as exc:
        return Response(
            f"Segment proxy error: {exc}",
            status=502,
            mimetype="text/plain",
        )

    if upstream.status_code not in (200, 206):
        code = upstream.status_code
        upstream.close()
        return Response(
            f"Segment upstream error {code}",
            status=502,
            mimetype="text/plain",
        )

    content_type = upstream.headers.get("Content-Type", "video/mp2t")
    resp_headers = {
        "Content-Type": content_type,
        "Cache-Control": "public, max-age=10",
        "Access-Control-Allow-Origin": "*",
    }
    if "Content-Length" in upstream.headers:
        resp_headers["Content-Length"] = upstream.headers["Content-Length"]

    def generate():
        try:
            with upstream:
                for chunk in upstream.iter_content(chunk_size=CHUNK_SIZE):
                    if chunk:
                        yield chunk
        except requests.RequestException:
            return

    return Response(
        generate(),
        status=200,
        headers=resp_headers,
    )


if __name__ == "__main__":
    try:
        from waitress import serve
        serve(app, host=HOST, port=PORT, threads=16)
    except ImportError:
        app.run(host=HOST, port=PORT, threaded=True)
