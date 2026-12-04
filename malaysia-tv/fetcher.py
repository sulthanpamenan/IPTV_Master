import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from channels import CHANNELS
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))

GIST_TOKEN = os.environ.get("MALAYSIA_TV_TOKEN", "").strip()
GIST_ID = os.environ.get("GIST_MALAYSIA_TV", "").strip()
GIST_FILENAME = "malaysia_tv.json"

DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"

BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}
BLOCKED_URL_PATTERNS = (
    "googletagmanager.com",
    "google-analytics.com",
    "doubleclick.net",
    "clarity.ms",
    "facebook.com",
    "hotjar.com",
)


def extract_expires(m3u8_url: str) -> int:
    match = re.search(r"[?&]expires=(\d+)", m3u8_url)
    return int(match.group(1)) if match else 0


def _route_handler(route):
    req = route.request
    if req.resource_type in BLOCKED_RESOURCE_TYPES:
        route.abort()
        return
    if any(pat in req.url for pat in BLOCKED_URL_PATTERNS):
        route.abort()
        return
    route.continue_()


def capture_m3u8(page_url: str, timeout_sec: int = 25) -> dict:
    captured_urls = []
    origin = "https://malaysia-tv.net"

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
                user_agent=DEFAULT_UA,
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

            if not chosen_url:
                return {"m3u8": "", "expires": 0}

            return {
                "m3u8": chosen_url,
                "expires": extract_expires(chosen_url),
                "headers": {
                    "User-Agent": DEFAULT_UA,
                    "Origin": origin,
                    "Referer": page_url,
                },
            }
        finally:
            browser.close()


def fetch_channel(ch: dict) -> tuple[str, dict]:
    name = ch["name"]
    try:
        data = capture_m3u8(ch["url"])
        if data.get("m3u8"):
            print(f"[OK] {name} -> {data['m3u8'][:85]}...")
            return name, data
        print(f"[MISS] {name}: .m3u8 not found")
    except Exception as exc:
        print(f"[ERR] {name}: {exc}")
    return name, {}


def update_gist(payload: dict) -> None:
    if not GIST_TOKEN or not GIST_ID:
        print("[WARN] MALAYSIA_TV_TOKEN or GIST_MALAYSIA_TV is empty; skipping Gist upload.")
        return

    api_url = f"https://api.github.com/gists/{GIST_ID}"
    headers = {
        "Authorization": f"Bearer {GIST_TOKEN}",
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

    with ThreadPoolExecutor(max_workers=8) as pool:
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

    out_path = Path(__file__).resolve().parent / GIST_FILENAME
    out_path.write_text(
        json.dumps(ordered_results, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    update_gist(ordered_results)
    print(f"[DONE] Finished in {time.time() - start:.1f}s ({len(ordered_results)}/{len(CHANNELS)} active).")


if __name__ == "__main__":
    main()
