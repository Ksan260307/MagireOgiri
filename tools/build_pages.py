"""GitHub Pages に置く画面を組み立てる。

    python tools/build_pages.py site

magireogiri/web の画面をそのまま使い、置き場所の違い（/static/ → static/）を直して pages.js を差し込むだけ。
遊んだ記録（data/）は入らない。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "magireogiri" / "web"
PAGES = {"player.html": "index.html", "host.html": "host.html", "history.html": "history.html"}
STATIC = ("app.css", "common.js", "pages.js", "player.js", "host.js", "history.js", "favicon.svg")
CSP = (
    "default-src 'self'; img-src 'self' data: http:; style-src 'self'; script-src 'self'; "
    "connect-src http:; base-uri 'none'; form-action 'self'"
)


def _replace(html: str, old: str, new: str) -> str:
    if old not in html:
        raise ValueError(f"画面の形が変わっていて組み立てられません: {old}")
    return html.replace(old, new)


def build_page(html: str) -> str:
    html = _replace(html, '<meta charset="utf-8">', f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{CSP}">')
    common = '<script src="/static/common.js"></script>'
    html = _replace(html, common, f'{common}\n<script src="/static/pages.js"></script>')
    return _replace(html, '"/static/', '"static/')


def build(out: Path) -> None:
    (out / "static").mkdir(parents=True, exist_ok=True)
    for source, target in PAGES.items():
        html = build_page((WEB_DIR / source).read_text(encoding="utf-8"))
        (out / target).write_text(html, encoding="utf-8", newline="\n")
    for name in STATIC:
        shutil.copyfile(WEB_DIR / name, out / "static" / name)


if __name__ == "__main__":
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    build(destination)
    print(f"{destination} に組み立てました")
