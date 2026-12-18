import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, request

BASE_DIR = Path(__file__).resolve().parent
for p in (str(BASE_DIR.parent), str(BASE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

load_dotenv(BASE_DIR / ".env")

from channels import CHANNELS
from utils import DEFAULT_USER_AGENT, clean_url_str, create_robust_session, load_json_cache, save_json_cache

app = Flask(__name__)

HOST = os.environ.get("PROXY_HOST", "0.0.0.0")
PORT = int(os.environ.get("PROXY_PORT", "5001"))
GIST_ID = (os.environ.get("GIST_ID") or os.environ.get("GIST_MALAYSIA_TV") or "").strip()
GIST_RAW_URL = (
    os.environ.get("MALAYSIA_TV_GIST_RAW")
    or (f"https://gist.githubusercontent.com/sulthanpamenan/{GIST_ID}/raw/malaysia_tv.json" if GIST_ID else "")
).strip()

CACHE_TTL_SEC = int(os.environ.get("CACHE_TTL_SEC", "90"))
TIMEOUT = (float(os.environ.get("CONNECT_TIMEOUT", "4.0")), float(os.environ.get("READ_TIMEOUT", "12.0")))
CACHE_FILE = BASE_DIR / ".cache_malaysia_tv.json"
DEFAULT_ORIGIN = "https://malaysia-tv.net"
DEFAULT_REFERER = "https://malaysia-tv.net/"

HTTP = create_robust_session({"User-Agent": DEFAULT_USER_AGENT})
_lock = threading.Lock()
_state = {"data": {}, "ts": 0.0, "inflight": False}


def _fetch_remote() -> dict:
    if not GIST_RAW_URL:
        raise ValueError("GIST_ID / MALAYSIA_TV_GIST_RAW has not been set")
    with HTTP.get(GIST_RAW_URL, params={"t": int(time.time())}, timeout=TIMEOUT) as r:
        r.raise_for_status()
        data = r.json()
    if not isinstance(data, dict) or not data:
        raise ValueError("Gist data is empty or invalid")
    save_json_cache(str(CACHE_FILE), data)
    return data


def _refresh_worker() -> None:
    try:
        fresh = _fetch_remote()
        with _lock:
            _state.update({"data": fresh, "ts": time.time()})
    except Exception as exc:
        print(f"[CACHE] Background refresh failed: {exc}")
    finally:
        with _lock:
            _state["inflight"] = False


def get_tokens(force_refresh: bool = False) -> dict:
    now = time.time()
    with _lock:
        if not _state["data"]:
            disk = load_json_cache(str(CACHE_FILE))
            if isinstance(disk, dict) and disk:
                _state["data"] = disk

        has_data = bool(_state["data"])
        stale = (now - _state["ts"]) >= CACHE_TTL_SEC or force_refresh
        if has_data and stale and not _state["inflight"]:
            _state["inflight"] = True
            threading.Thread(target=_refresh_worker, daemon=True).start()
            return dict(_state["data"])
        if has_data and not force_refresh:
            return dict(_state["data"])

    try:
        fresh = _fetch_remote()
        with _lock:
            _state.update({"data": fresh, "ts": time.time()})
        return dict(fresh)
    except Exception as exc:
        print(f"[CACHE] Sync fetch failed: {exc}")
        with _lock:
            return dict(_state["data"])


def _stream_headers(entry: dict) -> str:
    hdrs = entry.get("headers") or {}
    ua = str(hdrs.get("User-Agent") or DEFAULT_USER_AGENT).replace("\r", "").replace("\n", "").strip()
    origin = str(hdrs.get("Origin") or DEFAULT_ORIGIN).strip()
    return f"User-Agent={ua}&Origin={origin}&Referer={DEFAULT_REFERER}"


@app.route("/health")
def health():
    tokens = get_tokens()
    return jsonify({"status": "ok", "channels_with_token": len(tokens), "timestamp": datetime.now(timezone.utc).isoformat()})


@app.route("/playlist.m3u")
def playlist():
    tokens = get_tokens()
    host_prefix = request.host_url.rstrip("/")
    lines = ["#EXTM3U"]

    for ch in CHANNELS:
        name = ch["name"]
        entry = tokens.get(name) or {}
        url = clean_url_str(entry.get("m3u8") or "")
        radio = ch.get("type") == "radio"
        extra = ' radio="true"' if radio else ""

        lines.append(f'#EXTINF:-1 tvg-id="{ch["tvg_id"]}" tvg-name="{name}" tvg-logo="{ch["logo"]}" group-title="{ch["group"]}"{extra},{name}')
        if not url:
            lines.append(f"{host_prefix}/live?ch={quote(name, safe='')}")
            continue

        hdrs = _stream_headers(entry)
        if radio:
            lines.append(f"{url}|{hdrs}")
        else:
            lines.extend([
                "#KODIPROP:inputstream=inputstream.adaptive",
                "#KODIPROP:inputstream.adaptive.manifest_type=hls",
                f"#KODIPROP:inputstream.adaptive.stream_headers={hdrs}",
                url,
            ])

    return Response(
        "\n".join(lines) + "\n",
        mimetype="application/x-mpegurl",
        headers={"Content-Disposition": 'inline; filename="malaysia_tv.m3u"', "Cache-Control": "no-store"},
    )


@app.route("/live")
def live():
    name = request.args.get("ch", "").strip()
    if not name:
        return Response("The 'ch' parameter is required", status=400, mimetype="text/plain")

    tokens = get_tokens()
    entry = tokens.get(name) or {}
    url = clean_url_str(entry.get("m3u8") or "")
    exp = int(entry.get("expires") or 0)
    if not url or (exp and exp <= int(time.time())):
        get_tokens(force_refresh=True)
    if not url:
        return Response(f"Stream not yet available for '{name}'", status=404, mimetype="text/plain")
    return redirect(url, code=302)


if __name__ == "__main__":
    try:
        from waitress import serve
        serve(app, host=HOST, port=PORT, threads=16)
    except ImportError:
        app.run(host=HOST, port=PORT, threaded=True)
