import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from channels import CHANNELS
from utils import (
    DEFAULT_USER_AGENT,
    clean_url_str,
    create_robust_session,
    decode_base64_json,
    save_json_cache,
)

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GIST_ID = os.environ.get("GIST_ID", "").strip()
GIST_FILENAME = "malaysia_tv.json"

DEFAULT_ORIGIN = "https://malaysia-tv.net"
DEFAULT_REFERER = "https://malaysia-tv.net/"

BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}
BLOCKED_URL_PATTERNS = (
    "googletagmanager.com",
    "google-analytics.com",
    "doubleclick.net",
    "clarity.ms",
    "facebook.com",
    "hotjar.com",
)


def extract_expires(m3u8_url: str, fallback: int = 0) -> int:
    match = re.search(r"[?&]expires=(\d+)", m3u8_url)
    return int(match.group(1)) if match else fallback


def extract_tv3p_config(html: str) -> dict | None:
    match = re.search(r"data-tv3p-config=['\"](.*?)['\"]", html, re.DOTALL)
    if not match:
        return None
    raw = (
        match.group(1)
        .replace("&quot;", '"')
        .replace("&#039;", "'")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def decode_bootstrap_payload(raw_text: str) -> dict | None:
    cur = raw_text.strip().strip('"').strip("'")
    for _ in range(6):
        parsed = decode_base64_json(cur)
        if isinstance(parsed, dict) and parsed.get("url"):
            return parsed
        try:
            obj = json.loads(cur)
            if isinstance(obj, dict) and obj.get("url"):
                return obj
            if isinstance(obj, str) and obj != cur:
                cur = obj
                continue
        except ValueError:
            pass
        break
    return None


def fetch_via_bootstrap(page_url: str, timeout_sec: int = 15) -> dict | None:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Referer": DEFAULT_REFERER,
        "Origin": DEFAULT_ORIGIN,
    }
    session = create_robust_session(headers=headers)
    try:
        r_page = session.get(page_url, timeout=timeout_sec)
        r_page.raise_for_status()
        cfg = extract_tv3p_config(r_page.text)
        if not cfg or not cfg.get("signedEndpoint"):
            return None

        params = {
            "provider": cfg.get("signedProvider", ""),
            "channel": cfg.get("signedChannel", ""),
            "quality": cfg.get("signedQuality", ""),
        }
        r_boot = session.get(
            cfg["signedEndpoint"],
            params=params,
            headers={"Referer": page_url, "Accept": "application/json, text/plain, */*"},
            timeout=timeout_sec,
        )
        r_boot.raise_for_status()
        payload = decode_bootstrap_payload(r_boot.text)
        if not payload or not payload.get("url"):
            return None

        m3u8_url = clean_url_str(payload["url"])
        if not m3u8_url:
            return None
        exp_fallback = int(payload.get("expires_at") or 0)
        return {
            "m3u8": m3u8_url,
            "expires": extract_expires(m3u8_url, fallback=exp_fallback),
            "headers": {
                "User-Agent": DEFAULT_USER_AGENT,
                "Origin": DEFAULT_ORIGIN,
                "Referer": DEFAULT_REFERER,
            },
        }
    finally:
        session.close()


def _route_handler(route):
    req = route.request
    if req.resource_type in BLOCKED_RESOURCE_TYPES:
        route.abort()
        return
    if any(pat in req.url for pat in BLOCKED_URL_PATTERNS):
        route.abort()
        return
    route.continue_()


def capture_m3u8_playwright(page_url: str, timeout_sec: int = 25) -> dict:
    captured_urls = []

    def handle_response(resp):
        url = resp.url
        if ".m3u8" in url and url not in captured_urls:
            captured_urls.append(url)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--autoplay-policy=no-user-gesture-required",
                "--mute-audio",
            ],
        )
        try:
            context = browser.new_context(
                user_agent=DEFAULT_USER_AGENT,
                viewport={"width": 1280, "height": 720},
                ignore_https_errors=True,
            )
            page = context.new_page()
            page.route("**/*", _route_handler)
            page.on("response", handle_response)

            page.goto(
                page_url,
                wait_until="domcontentloaded",
                timeout=timeout_sec * 1000,
            )

            deadline = time.time() + min(timeout_sec, 18)
            chosen_url = None
            while time.time() < deadline:
                streamer_urls = [u for u in captured_urls if "streamer/" in u]
                if streamer_urls:
                    chosen_url = streamer_urls[0]
                    break
                if captured_urls:
                    chosen_url = captured_urls[0]
                page.wait_for_timeout(400)

            if not chosen_url and captured_urls:
                chosen_url = captured_urls[0]

            chosen_url = clean_url_str(chosen_url or "")
            if not chosen_url:
                return {"m3u8": "", "expires": 0}

            return {
                "m3u8": chosen_url,
                "expires": extract_expires(chosen_url),
                "headers": {
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Origin": DEFAULT_ORIGIN,
                    "Referer": DEFAULT_REFERER,
                },
            }
        finally:
            browser.close()


def fetch_channel(ch: dict) -> tuple[str, dict]:
    name = ch["name"]
    page_url = ch["url"]
    try:
        data = fetch_via_bootstrap(page_url)
        if data and data.get("m3u8"):
            print(f"[OK:BOOT] {name} -> {data['m3u8'][:85]}...")
            return name, data

        fb = capture_m3u8_playwright(page_url)
        if fb.get("m3u8"):
            print(f"[OK:PW] {name} -> {fb['m3u8'][:85]}...")
            return name, fb

        print(f"[MISS] {name}: .m3u8 not found")
    except Exception as exc:
        print(f"[ERR] {name}: {exc}")
    return name, {}


def update_gist(payload: dict) -> None:
    if not GITHUB_TOKEN or not GIST_ID:
        print("[WARN] GITHUB_TOKEN or GIST_ID is empty; skipping Gist upload.")
        return

    api_url = f"https://api.github.com/gists/{GIST_ID}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    body = {
        "files": {
            GIST_FILENAME: {
                "content": json.dumps(payload, indent=2, ensure_ascii=False)
            }
        }
    }
    resp = requests.patch(api_url, headers=headers, json=body, timeout=20)
    resp.raise_for_status()
    print(f"[GIST] Successfully updated {GIST_FILENAME} ({len(payload)} channels).")


def main():
    start = time.time()
    results = {}

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fetch_channel, ch): ch for ch in CHANNELS}
        for fut in as_completed(futures):
            name, data = fut.result()
            if data:
                results[name] = data

    ordered_results = {
        ch["name"]: results[ch["name"]]
        for ch in CHANNELS
        if ch["name"] in results
    }

    out_path = BASE_DIR / GIST_FILENAME
    save_json_cache(str(out_path), ordered_results)

    update_gist(ordered_results)
    print(f"[DONE] Finished in {time.time() - start:.1f}s ({len(ordered_results)}/{len(CHANNELS)} active).")


if __name__ == "__main__":
    main()
