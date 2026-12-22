"""コマンドの入り口。

    python run.py              # 起動（serve と同じ）
    python run.py serve --port 8780 --no-open
    python run.py check        # Claude のログイン状態と、お題づくりを試す
"""

from __future__ import annotations

import argparse
import sys
from urllib.parse import urlsplit

from . import APP_NAME, __version__
from .ai import AiError, ClaudeBackend, ClaudeCli
from .server import DEFAULT_PAGES_URL


def _utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def _pages_url(value: str) -> str:
    if value and not (value.startswith("https://") and urlsplit(value).netloc):
        raise argparse.ArgumentTypeError("https:// で始まる URL を指定してください")
    return value.rstrip("/") + "/" if value else ""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="magireogiri", description=f"{APP_NAME}: AI がまぎれこむ大喜利")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="ゲームを起動する（引数なしのときはこれ）")
    serve.add_argument("--port", type=int, default=8780, help="待ち受けるポート（既定: 8780）")
    serve.add_argument(
        "--bind",
        default="0.0.0.0",
        help="待ち受けるアドレス（既定: 0.0.0.0＝家の Wi-Fi のスマホから参加できる。127.0.0.1 にするとこの PC だけ）",
    )
    serve.add_argument("--no-open", action="store_true", help="親画面をブラウザで自動で開かない")
    serve.add_argument("--offline", action="store_true", help="Claude を使わない練習モード")
    serve.add_argument("--claude", metavar="PATH", help="claude コマンドの場所（見つからないとき）")
    serve.add_argument("--data", metavar="DIR", help="記録を置くフォルダ（既定: このアプリの data フォルダ）")

    serve.add_argument("--pages", action="store_true", help="GitHub Pages に置いた親画面を開く")
    serve.add_argument(
        "--pages-url",
        metavar="URL",
        type=_pages_url,
        default=DEFAULT_PAGES_URL,
        help='画面を置いた GitHub Pages の URL（既定: %(default)s。"" にすると Pages の画面からは使えなくなる）',
    )

    check = sub.add_parser("check", help="Claude のログイン状態を確かめ、お題を 1 つ作ってみる")
    check.add_argument("--claude", metavar="PATH", help="claude コマンドの場所")
    check.add_argument("--model", default="sonnet")
    return parser


def run_check(claude_path: str | None, model: str) -> int:
    cli = ClaudeCli(claude_path)
    print(f"claude コマンド: {cli.path or '見つかりません'}")
    status = cli.status()
    print(f"状態: {status['message']}")
    if not status.get("logged_in"):
        return 1
    try:
        odai = ClaudeBackend(cli).generate_odai(1, "", [], model)
    except AiError as err:
        print(f"お題づくりに失敗しました: {err}")
        return 1
    print(f"お題の例: {odai[0]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return run_check(args.claude, args.model)
    from .server import serve

    if args.command is None:
        args = build_parser().parse_args(["serve", *(argv or [])])
    try:
        serve(
            port=args.port,
            bind=args.bind,
            open_browser=not args.no_open,
            offline=args.offline,
            claude_path=args.claude,
            data_dir=args.data,
            pages_url=args.pages_url,
            open_pages=args.pages,
        )
    except OSError as err:
        print(f"起動できませんでした: {err}", file=sys.stderr)
        return 1
    return 0
