"""家の Wi-Fi の中だけで動く Web サーバー。

- 親画面（/host）はゲームを開いた PC からだけ開ける。操作には起動ごとに作る合言葉（host token）が要る。
- プレイヤーはスマホで QR を読み、名前を入れて参加する。参加すると自分専用の合言葉（player token）を受け取る。
- GitHub Pages に置いた画面からも使える。許すのは pages_url の送信元だけ（ほかのサイトからは読めないし操作もできない）。
- 画面の更新は Server-Sent Events（/api/events）で「変わったよ」とだけ知らせ、中身は各自が取りに来る。
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import APP_NAME, __version__, qr
from .ai import ClaudeBackend, OfflineBackend
from .controller import Controller
from .game import GameError, GameRoom
from .logstore import LogStore
from .netutil import LOCAL_BINDS, is_loopback, lan_ip, lan_problem

WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "app.css": "text/css; charset=utf-8",
    "common.js": "text/javascript; charset=utf-8",
    "player.js": "text/javascript; charset=utf-8",
    "host.js": "text/javascript; charset=utf-8",
    "history.js": "text/javascript; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
PAGES = {"/": "player.html", "/host": "host.html", "/history": "history.html"}
MAX_BODY = 8 * 1024
DEFAULT_PAGES_URL = "https://ksan260307.github.io/MagireOgiri/"
EVENT_HEARTBEAT = 15.0
CLAUDE_STATUS_TTL = 60.0
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
_HOST_RE = re.compile(r"^(?:localhost|\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-fA-F:.]+\])(?::\d{1,5})?$")
_LOCAL_HOST_RE = re.compile(r"^(?:localhost|127\.\d{1,3}\.\d{1,3}\.\d{1,3}|\[::1\])(?::\d{1,5})?$")


class App:
    def __init__(self, controller: Controller, join_url: str, *, bind: str, port: int | None = None, pages_url: str = ""):
        self.controller = controller
        self.join_url = join_url
        self.bind = bind
        self.port = port  # 全部のネットワークで待ち受けるときは、開くたびに今のアドレスを調べ直す
        self.pages_url = pages_url  # 空なら Pages の画面からは使えない
        parts = urlsplit(pages_url)
        self.pages_origin = f"{parts.scheme}://{parts.netloc}" if pages_url else ""
        self.host_token = secrets.token_urlsafe(24)
        self._qr_url = ""
        self._qr_svg = ""
        self._qr_lock = threading.Lock()
        self._claude_status: dict | None = None
        self._claude_checked = 0.0
        self._claude_lock = threading.Lock()

    def join_info(self) -> tuple[str, str, str | None]:
        """（スマホ用の URL、その QR の SVG、つながらない理由か None）"""
        if self.port and self.bind in ("", "0.0.0.0"):
            ip = lan_ip()
            url = f"http://{ip}:{self.port}/"
        else:
            url = self.join_url
            ip = urlsplit(url).hostname or ""
        with self._qr_lock:
            if url != self._qr_url:
                self._qr_url, self._qr_svg = url, qr.to_svg(url)
            svg = self._qr_svg
        return url, svg, lan_problem(ip, self.bind)

    def pages_join_url(self, join_url: str) -> str:
        """Pages の画面で参加する URL。アドレスは # の後ろなので GitHub には送られない。"""
        return f"{self.pages_url}#server={urlsplit(join_url).netloc}" if self.pages_url else ""

    def claude_status(self, refresh: bool = False) -> dict:
        with self._claude_lock:
            if refresh or self._claude_status is None or time.time() - self._claude_checked > CLAUDE_STATUS_TTL:
                self._claude_status = self.controller.backend.status()
                self._claude_checked = time.time()
            return dict(self._claude_status)


class Handler(BaseHTTPRequestHandler):
    server_version = "MagireOgiri/" + __version__
    app: App  # make_server で差し込む

    def log_message(self, format, *args):  # noqa: A002 - 標準の名前
        pass

    # ------------------------------------------------------------------ 共通

    @property
    def controller(self) -> Controller:
        return self.app.controller

    def _headers(self, status: int, content_type: str, length: int | None = None, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Vary", "Origin")
        if self._from_pages():
            self.send_header("Access-Control-Allow-Origin", self.app.pages_origin)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self._headers(status, content_type, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, data) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _host_header_ok(self, local_only: bool = False) -> bool:
        host = self.headers.get("Host", "")
        return bool((_LOCAL_HOST_RE if local_only else _HOST_RE).match(host))

    def _from_pages(self) -> bool:
        return bool(self.app.pages_origin) and self.headers.get("Origin", "") == self.app.pages_origin

    def _from_this_pc(self) -> bool:
        return is_loopback(self.client_address[0]) and self._host_header_ok(local_only=True)

    def _is_host(self) -> bool:
        token = self.headers.get("X-Host-Token", "")
        return bool(token) and self._from_this_pc() and secrets.compare_digest(token, self.app.host_token)

    def _player(self):
        token = self.headers.get("X-Player-Token", "")
        with self.controller.lock:
            player = self.controller.room.by_token(token)
            if player is not None:
                self.controller.room.touch(player)
            return player

    def _read_json(self) -> dict | None:
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            self._error(415, "JSON で送ってください")
            return None
        origin = self.headers.get("Origin")
        if origin and not self._from_pages() and urlsplit(origin).netloc != self.headers.get("Host", ""):
            self._error(403, "ほかのサイトからの操作は受け付けません")
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._error(413, "送られたデータが大きすぎます")
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._error(400, "JSON の形が正しくありません")
            return None
        if not isinstance(data, dict):
            self._error(400, "JSON の形が正しくありません")
            return None
        return data

    # ------------------------------------------------------------------ GET

    def do_OPTIONS(self):
        """Pages の画面が操作の前に送ってくる確認（CORS プリフライト）。"""
        if not self._host_header_ok() or not self._from_pages():
            return self._error(403, "ほかのサイトからの操作は受け付けません")
        self._headers(204, "text/plain; charset=utf-8", 0, {
            "Access-Control-Allow-Methods": "GET, POST",
            "Access-Control-Allow-Headers": "Content-Type, X-Host-Token, X-Player-Token",
            "Access-Control-Allow-Private-Network": "true",
            "Access-Control-Max-Age": "600",
        })

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_header_ok():
            return self._error(403, "このアドレスでは開けません")
        path = urlsplit(self.path).path
        if path in PAGES:
            if path == "/host" and not self._from_this_pc():
                body = (
                    "<!DOCTYPE html><meta charset='utf-8'><title>まぎれ大喜利</title>"
                    "<p>親画面は、ゲームを起動した PC でだけ開けます。スマホの方は QR コードから参加してください。</p>"
                ).encode("utf-8")
                return self._send(403, body, "text/html; charset=utf-8")
            body = (WEB_DIR / PAGES[path]).read_bytes()
            return self._send(200, body, "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if name in STATIC_FILES:
                return self._send(200, (WEB_DIR / name).read_bytes(), STATIC_FILES[name])
            return self._error(404, "見つかりません")
        if path == "/favicon.ico":
            return self._send(200, (WEB_DIR / "favicon.svg").read_bytes(), "image/svg+xml")
        if path == "/api/state":
            host = self._is_host()
            player = None if host else self._player()
            return self._json(200, self.controller.view(player, host))
        if path == "/api/events":
            return self._events()
        if path == "/api/qr.svg":
            join_url, svg, _ = self.app.join_info()
            if parse_qs(urlsplit(self.path).query).get("for") == ["pages"] and self.app.pages_url:
                svg = qr.to_svg(self.app.pages_join_url(join_url))
            return self._send(200, svg.encode("utf-8"), "image/svg+xml")
        if path == "/api/info":
            return self._json(200, {"app": APP_NAME, "version": __version__, "join_url": self.app.join_info()[0]})
        if path == "/api/host/session":
            if not self._from_this_pc():
                return self._error(403, "親画面は、ゲームを起動した PC でだけ開けます")
            join_url, _, problem = self.app.join_info()
            return self._json(200, {
                "token": self.app.host_token,
                "join_url": join_url,
                "pages_join_url": self.app.pages_join_url(join_url),
                "lan_warning": problem,
            })
        if path == "/api/claude":
            if not self._is_host():
                return self._error(403, "親画面からだけ確かめられます")
            return self._json(200, self.app.claude_status())
        if path == "/api/learning":
            return self._json(200, self.controller.learning_summary())
        if path == "/api/history":
            return self._json(200, {"games": self.controller.store.summaries()})
        if path.startswith("/api/history/"):
            log = self.controller.store.load(path[len("/api/history/"):])
            if log is None:
                return self._error(404, "そのゲームの記録はありません")
            return self._json(200, log)
        return self._error(404, "見つかりません")

    def _events(self) -> None:
        self._headers(200, "text/event-stream; charset=utf-8", extra={"X-Accel-Buffering": "no"})
        version = -1
        try:
            self.wfile.write(b"retry: 2000\n\n")
            while not self.server.stopping.is_set():
                current = self.controller.wait(version, EVENT_HEARTBEAT)
                if current != version:
                    version = current
                    self.wfile.write(f"event: v\ndata: {version}\n\n".encode("ascii"))
                else:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            return

    # ------------------------------------------------------------------ POST

    def do_POST(self):
        if not self._host_header_ok():
            return self._error(403, "このアドレスでは開けません")
        path = urlsplit(self.path).path
        data = self._read_json()
        if data is None:
            return
        try:
            if path == "/api/join":
                return self._join(data)
            if path == "/api/control":
                return self._control(data)
            if path == "/api/claude/check":
                if not self._is_host():
                    return self._error(403, "親画面からだけ確かめられます")
                return self._json(200, self.app.claude_status(refresh=True))
            if path.startswith("/api/history/") and path.endswith("/delete"):
                if not self._is_host():
                    return self._error(403, "記録は親画面からだけ消せます")
                game_id = path[len("/api/history/"): -len("/delete")]
                ok = self.controller.store.delete(game_id)
                with self.controller.lock:
                    self.controller._profile = None
                return self._json(200 if ok else 404, {"ok": ok})
            player = self._player()
            if player is None:
                return self._error(401, "参加し直してください")
            if path == "/api/answer":
                self.controller.act(self.controller.room.submit_answer, player, data.get("text"))
            elif path == "/api/vote":
                self.controller.act(self.controller.room.vote, player, data.get("alias"))
            elif path == "/api/leave":
                self.controller.act(self.controller.room.remove, player.id)
            else:
                return self._error(404, "見つかりません")
            return self._json(200, {"ok": True})
        except GameError as err:
            return self._error(409, str(err))

    def _join(self, data: dict) -> None:
        player = self.controller.act(self.controller.room.join, data.get("name"))
        self._json(200, {"token": player.token, "id": player.id, "name": player.name})

    def _control(self, data: dict) -> None:
        host = self._is_host()
        player = None if host else self._player()
        with self.controller.lock:
            leader = self.controller.room.leader
        if not host and not (player and leader and player.id == leader.id):
            return self._error(403, "進行は親画面か、いちばん最初に参加した人（★）だけができます")
        action = data.get("action")
        room = self.controller.room
        c = self.controller
        if action == "settings":
            c.act(room.update_settings, data.get("settings"))
        elif action == "start":
            c.start()
        elif action == "next":
            c.act(room.advance)
        elif action == "close":
            with c.lock:
                phase = room.phase
            c.act(room.close_votes if phase == "voting" else room.close_answers)
        elif action == "abort":
            c.abort()
        elif action == "lobby":
            c.back_to_lobby()
        elif action == "kick":
            target = data.get("player")
            c.act(room.remove, target if isinstance(target, str) else "")
        else:
            return self._error(400, "知らない操作です")
        self._json(200, {"ok": True})


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stopping = threading.Event()


def make_server(app: App, port: int, bind: str, tries: int = 10) -> _Server:
    handler = type("BoundHandler", (Handler,), {"app": app})
    last: OSError | None = None
    for candidate in range(port, port + tries):
        try:
            return _Server((bind, candidate), handler)
        except OSError as err:
            last = err
            if port == 0:
                break
    raise OSError(f"ポート {port}〜{port + tries - 1} がすべて使われています（{last}）")


def build_app(*, port: int, bind: str, offline: bool, claude_path: str | None, store: LogStore | None = None):
    from .ai import ClaudeCli

    store = store or LogStore()
    store.close_stale()
    backend = OfflineBackend() if offline else ClaudeBackend(ClaudeCli(claude_path))
    controller = Controller(GameRoom(), backend, store)
    return controller, store


def serve(
    *, port: int, bind: str, open_browser: bool, offline: bool, claude_path: str | None, data_dir: str | None = None,
    pages_url: str = DEFAULT_PAGES_URL, open_pages: bool = False,
) -> None:
    store = LogStore(Path(data_dir) / "logs") if data_dir else None
    controller, store = build_app(port=port, bind=bind, offline=offline, claude_path=claude_path, store=store)
    print(f"  記録の場所: {store.directory}")
    # まず仮の URL で作り、実際のポートが決まってから入れ直す
    app = App(controller, "http://127.0.0.1/", bind=bind, pages_url=pages_url)
    httpd = make_server(app, port, bind)
    actual_port = httpd.server_address[1]
    fixed_ip = "127.0.0.1" if bind in LOCAL_BINDS else bind
    app.join_url = f"http://{fixed_ip}:{actual_port}/"
    app.port = actual_port
    join_url, _, problem = app.join_info()
    host_url = f"http://localhost:{actual_port}/host"
    print(f"{APP_NAME} を起動しました")
    print(f"  親画面（この PC）: {host_url}")
    if pages_url:
        pages_host_url = f"{pages_url}host.html#server=localhost:{actual_port}"
        print(f"  親画面（Pages 版）: {pages_host_url}")
        if open_pages:
            host_url = pages_host_url
    print(f"  スマホの参加用   : {join_url}")
    if problem and bind not in LOCAL_BINDS:
        print(f"  ※ 注意: {problem}")
    if offline:
        print("  ※ 練習モード: Claude を使わず、用意したお題と予備の回答で動きます")
    print("終わるときは、この画面を閉じるか Ctrl+C を押してください。")
    threading.Thread(target=app.claude_status, daemon=True).start()
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(host_url)).start()
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.stopping.set()
        controller.stop()
        with controller.changed:
            controller.changed.notify_all()
        httpd.server_close()
