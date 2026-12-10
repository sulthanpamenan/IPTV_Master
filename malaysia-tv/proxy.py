import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, request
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
CONNECT_TIMEOUT = float(os.environ.get("CONNECT_TIMEOUT", "4.0"))
READ_TIMEOUT = float(os.environ.get("READ_TIMEOUT", "12.0"))
CACHE_FILE = BASE_DIR / ".cache_malaysia_tv.json"

DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
DEFAULT_ORIGIN = "https://malaysia-tv.net"
DEFAULT_REFERER = "https://malaysia-tv.net/"

_lock = threading.Lock()
_refresh_inflight = False
_cache_data: dict = {}
_last_fetch_ts: float = 0.0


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
        pool_connections=16,
        pool_maxsize=24,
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
        CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _fetch_remote_tokens() -> dict:
    if not GIST_RAW_URL:
        raise ValueError("GIST_ID / MALAYSIA_TV_GIST_RAW has not been set")
    with HTTP.get(
        GIST_RAW_URL,
        params={"t": int(time.time())},
        headers={"User-Agent": DEFAULT_UA},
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

    try:
        fresh = _fetch_remote_tokens()
        with _lock:
            _cache_data = fresh
            _last_fetch_ts = time.time()
        return dict(fresh)
    except Exception as exc:
        print(f"[CACHE] Sync fetch failed: {exc}")
        with _lock:
            return dict(_cache_data) if _cache_data else {}


def _build_stream_headers(entry: dict) -> str:
    hdrs = entry.get("headers") or {}
    ua = hdrs.get("User-Agent") or DEFAULT_UA
    origin = hdrs.get("Origin") or DEFAULT_ORIGIN
    return f"User-Agent={ua}&Origin={origin}&Referer={DEFAULT_REFERER}"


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
    tokens = get_tokens()
    host_prefix = request.host_url.rstrip("/")
    lines = ["#EXTM3U"]

    for ch in CHANNELS:
        ch_name = ch["name"]
        entry = tokens.get(ch_name) or {}
        raw_m3u8 = (entry.get("m3u8") or "").strip()

        attrs = [
            f'tvg-id="{ch["tvg_id"]}" tvg-name="{ch_name}" tvg-logo="{ch["logo"]}" group-title="{ch["group"]}"',
        ]
        if ch.get("type") == "radio":
            attrs.append('radio="true"')

        lines.append(f'#EXTINF:-1 {" ".join(attrs)},{ch_name}')

        if raw_m3u8:
            header_str = _build_stream_headers(entry)
            if ch.get("type") != "radio":
                lines.append("#KODIPROP:inputstream=inputstream.adaptive")
                lines.append("#KODIPROP:inputstream.adaptive.manifest_type=hls")
                lines.append(f"#KODIPROP:inputstream.adaptive.stream_headers={header_str}")
                lines.append(raw_m3u8)
            else:
                lines.append(f"{raw_m3u8}|{header_str}")
        else:
            lines.append(f"{host_prefix}/live?ch={quote(ch_name, safe='')}")

    return Response(
        "\n".join(lines) + "\n",
        mimetype="application/x-mpegurl",
        headers={
            "Content-Disposition": 'inline; filename="malaysia_tv.m3u"',
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        },
    )


@app.route("/live")
def live():
    ch_name = request.args.get("ch", "").strip()
    if not ch_name:
        return Response("The 'ch' parameter is required", status=400, mimetype="text/plain")

    tokens = get_tokens()
    entry = tokens.get(ch_name) or {}
    raw_m3u8 = (entry.get("m3u8") or "").strip()
    expires_ts = int(entry.get("expires") or 0)
    is_expired = bool(expires_ts and expires_ts <= int(time.time()))

    if not raw_m3u8 or is_expired:
        tokens = get_tokens(force_refresh=True)
        refreshed = tokens.get(ch_name) or {}
        if refreshed.get("m3u8"):
            entry = refreshed
            raw_m3u8 = entry["m3u8"].strip()

    if not raw_m3u8:
        return Response(f"Stream not yet available for '{ch_name}'", status=404, mimetype="text/plain")

    return redirect(raw_m3u8, code=302)


if __name__ == "__main__":
    try:
        from waitress import serve
        serve(app, host=HOST, port=PORT, threads=16)
    except ImportError:
        app.run(host=HOST, port=PORT, threaded=True)
