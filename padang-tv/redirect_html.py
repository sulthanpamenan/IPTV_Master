import html
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TARGET_URL = "https://sulthanpamenan.github.io/IPTV_Master/padang-tv/"
OUTPUT_HTML = os.path.join(BASE_DIR, "index.html")


def build_redirect_html(target_url: str, title: str = "Padang TV — IPTV Master") -> str:
    safe_url = html.escape(target_url, quote=True)
    safe_title = html.escape(title, quote=False)
    js_url = target_url.replace("\\", "\\\\").replace('"', '\\"')

    return f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <meta http-equiv="X-UA-Compatible" content="IE=edge">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="refresh" content="0; url={safe_url}">
  <title>{safe_title}</title>
  <script>
    window.location.replace("{js_url}");
  </script>
</head>
<body>
  <p>Mengalihkan ke <a href="{safe_url}">{safe_url}</a>...</p>
</body>
</html>
"""


def main() -> None:
    html_content = build_redirect_html(TARGET_URL)
    with open(OUTPUT_HTML, "w", encoding="utf-8", newline="\n") as f:
        f.write(html_content)

    print(f"[SUCCESS] Generated {OUTPUT_HTML} -> {TARGET_URL}")


if __name__ == "__main__":
    main()
