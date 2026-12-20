import http.client
import json
import socket
import threading
import time

import pytest

from magireogiri.ai import AiError
from magireogiri.controller import Controller
from magireogiri.game import GameRoom
from magireogiri.logstore import LogStore
from magireogiri.server import App, make_server


class FakeBackend:
    def __init__(self, fail_answers=False):
        self.fail_answers = fail_answers
        self.guidances = []

    def status(self):
        return {"available": True, "logged_in": True, "message": "テスト"}

    def generate_odai(self, count, theme, avoid, model):
        return [f"テストのお題{i}" for i in range(count)]

    def generate_answers(self, odai, personas, guidance, model):
        self.guidances.append(guidance)
        if self.fail_answers:
            raise AiError("つながりません")
        return [f"AIの答え{i}" for i in range(len(personas))]


@pytest.fixture
def server(tmp_path):
    backend = FakeBackend()
    store = LogStore(tmp_path / "logs")
    controller = Controller(GameRoom(), backend, store, tick_seconds=0.05, retries=0)
    app = App(controller, "http://127.0.0.1:1/", bind="127.0.0.1")
    httpd = make_server(app, 0, "127.0.0.1")
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield httpd, app, backend, store
    httpd.stopping.set()
    controller.stop()
    with controller.changed:
        controller.changed.notify_all()
    httpd.shutdown()
    httpd.server_close()


def call(httpd, method, path, body=None, headers=None, host=None):
    port = httpd.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    sent = {"Host": host or f"127.0.0.1:{port}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        sent["Content-Type"] = "application/json"
    sent.update(headers or {})
    conn.request(method, path, body=data, headers=sent)
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = raw
    return response.status, payload, {k.lower(): v for k, v in response.getheaders()}


def wait_for(httpd, headers, predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, state, _ = call(httpd, "GET", "/api/state", headers=headers)
        if predicate(state):
            return state
        time.sleep(0.03)
    raise AssertionError(f"状態が変わりませんでした: {state.get('phase')}")


def host_headers(httpd):
    status, session, _ = call(httpd, "GET", "/api/host/session")
    assert status == 200
    return {"X-Host-Token": session["token"]}


def test_pages_and_security_headers(server):
    httpd, *_ = server
    for path in ("/", "/host", "/history", "/static/app.css", "/static/player.js", "/api/qr.svg"):
        status, _, headers = call(httpd, "GET", path)
        assert status == 200, path
    _, _, headers = call(httpd, "GET", "/")
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert call(httpd, "GET", "/static/../server.py")[0] == 404


def test_dns_rebinding_hosts_are_refused(server):
    httpd, *_ = server
    assert call(httpd, "GET", "/api/state", host="evil.example:80")[0] == 403
    assert call(httpd, "GET", "/api/host/session", host="192.168.10.20:8780")[0] == 403  # 親画面の合言葉はこの PC の名前でだけ
    assert call(httpd, "GET", "/api/state", host="192.168.10.20:8780")[0] == 200  # スマホは IP で来る


def test_post_rules(server):
    httpd, *_ = server
    port = httpd.server_address[1]
    assert call(httpd, "POST", "/api/join", {"name": "a"}, headers={"Origin": "http://evil.example"})[0] == 403
    assert call(httpd, "POST", "/api/join", {"name": "a"}, headers={"Origin": f"http://127.0.0.1:{port}"})[0] == 200
    assert call(httpd, "POST", "/api/join", {"name": "b"}, headers={"Content-Type": "text/plain"})[0] == 415
    assert call(httpd, "POST", "/api/answer", {"text": "x"})[0] == 401
    assert call(httpd, "POST", "/api/control", {"action": "start"})[0] == 403
    assert call(httpd, "POST", "/api/control", {"action": "start"}, headers={"X-Host-Token": "wrong"})[0] == 403


def test_full_game_over_http(server):
    httpd, app, backend, store = server
    host = host_headers(httpd)
    tokens = []
    for name in ("たろう", "はなこ", "じろう"):
        status, joined, _ = call(httpd, "POST", "/api/join", {"name": name})
        assert status == 200
        tokens.append({"X-Player-Token": joined["token"]})
    # ★（最初の人）以外は進行できない
    assert call(httpd, "POST", "/api/control", {"action": "start"}, headers=tokens[1])[0] == 403
    assert call(httpd, "POST", "/api/control", {"action": "settings", "settings": {"rounds": 1, "odai_per_round": 1}}, headers=tokens[0])[0] == 200
    assert call(httpd, "POST", "/api/control", {"action": "start"}, headers=host)[0] == 200
    state = wait_for(httpd, tokens[0], lambda s: s["phase"] == "answering")
    assert state["odai"]["text"] == "テストのお題0"
    assert state["me"]["alias"]["emoji"]
    for i, headers in enumerate(tokens):
        assert call(httpd, "POST", "/api/answer", {"text": f"人の答え{i}"}, headers=headers)[0] == 200
    state = wait_for(httpd, tokens[0], lambda s: s["phase"] == "reveal")
    texts = sorted(a["text"] for a in state["revealed"][0]["answers"])
    assert texts == sorted(["人の答え0", "人の答え1", "人の答え2", "AIの答え0"])
    assert call(httpd, "POST", "/api/control", {"action": "next"}, headers=tokens[0])[0] == 200
    state = wait_for(httpd, tokens[0], lambda s: s["phase"] == "voting")
    me = state["me"]["alias"]["key"]
    target = next(a["key"] for a in state["aliases"] if a["key"] != me)
    for headers in tokens:
        _, s, _ = call(httpd, "GET", "/api/state", headers=headers)
        mine = s["me"]["alias"]["key"]
        choice = next(a["key"] for a in s["aliases"] if a["key"] != mine)
        assert call(httpd, "POST", "/api/vote", {"alias": choice}, headers=headers)[0] == 200
    state = wait_for(httpd, tokens[0], lambda s: s["phase"] == "round_result")
    assert any(r["is_ai"] for r in state["result"]["reveal"])
    assert call(httpd, "GET", "/api/learning")[1]["games"] == 0  # 遊んでいる最中のゲームは学ばない
    call(httpd, "POST", "/api/control", {"action": "next"}, headers=host)
    state = wait_for(httpd, host, lambda s: s["phase"] == "final")
    assert state["winners"]
    learning = call(httpd, "GET", "/api/learning")[1]
    assert learning["games"] == 1 and learning["human_answers"] == 3  # 終わったらすぐ学習に入る
    # 記録が見られる
    _, history, _ = call(httpd, "GET", "/api/history")
    game_id = history["games"][0]["id"]
    _, log, _ = call(httpd, "GET", f"/api/history/{game_id}")
    assert log["status"] == "finished"
    assert any(p["kind"] == "ai" for p in log["participants"])
    for headers in tokens:
        assert headers["X-Player-Token"] not in json.dumps(log, ensure_ascii=False)
    # もう一度
    assert call(httpd, "POST", "/api/control", {"action": "lobby"}, headers=tokens[0])[0] == 200
    state = wait_for(httpd, host, lambda s: s["phase"] == "lobby")
    assert len(state["players"]) == 3


def test_game_in_progress_is_not_in_history_and_learning_uses_past_games(server):
    httpd, app, backend, store = server
    host = host_headers(httpd)
    tokens = [{"X-Player-Token": call(httpd, "POST", "/api/join", {"name": n})[1]["token"]} for n in ("a", "b")]
    call(httpd, "POST", "/api/control", {"action": "settings", "settings": {"rounds": 1, "odai_per_round": 2, "ai_count": 2}}, headers=host)
    call(httpd, "POST", "/api/control", {"action": "start"}, headers=host)
    state = wait_for(httpd, host, lambda s: s["phase"] == "answering")
    assert state["mode"] == "find_human" and state["odai"]["total"] == 4
    assert call(httpd, "GET", "/api/history")[1]["games"] == []
    for i, headers in enumerate(tokens):
        call(httpd, "POST", "/api/answer", {"text": f"短いw{i}"}, headers=headers)
    wait_for(httpd, host, lambda s: s["phase"] == "reveal")
    call(httpd, "POST", "/api/control", {"action": "next"}, headers=host)
    wait_for(httpd, host, lambda s: s["phase"] == "answering" and s["odai"]["number"] == 2)
    time.sleep(0.2)
    assert "短いw0" in backend.guidances[-1]  # 同じゲームの前の回答を手本にしている
    call(httpd, "POST", "/api/control", {"action": "abort"}, headers=host)
    wait_for(httpd, host, lambda s: s["phase"] == "lobby")
    games = call(httpd, "GET", "/api/history")[1]["games"]
    assert games[0]["status"] == "aborted"
    learning = call(httpd, "GET", "/api/learning")[1]
    assert learning["human_answers"] == 2 and learning["games"] == 1


def test_ai_failure_uses_fallback_and_tells_host(server):
    httpd, app, backend, store = server
    backend.fail_answers = True
    host = host_headers(httpd)
    tokens = [{"X-Player-Token": call(httpd, "POST", "/api/join", {"name": n})[1]["token"]} for n in ("a", "b", "c")]
    call(httpd, "POST", "/api/control", {"action": "start"}, headers=host)
    wait_for(httpd, host, lambda s: s["phase"] == "answering")
    for headers in tokens:
        call(httpd, "POST", "/api/answer", {"text": "x"}, headers=headers)
    state = wait_for(httpd, host, lambda s: s["phase"] == "reveal")
    assert any("予備の回答" in n["text"] for n in state["notices"])
    _, player_state, _ = call(httpd, "GET", "/api/state", headers=tokens[0])
    assert "notices" not in player_state


def test_events_stream_sends_versions(server):
    httpd, *_ = server
    port = httpd.server_address[1]
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(f"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
    data = b""
    while b"event: v" not in data:
        data += sock.recv(1024)
    call(httpd, "POST", "/api/join", {"name": "a"})
    while data.count(b"event: v") < 2:
        data += sock.recv(1024)
    sock.close()
    assert b"text/event-stream" in data


def test_kick_and_leave(server):
    httpd, *_ = server
    host = host_headers(httpd)
    a = call(httpd, "POST", "/api/join", {"name": "a"})[1]
    b = call(httpd, "POST", "/api/join", {"name": "b"})[1]
    assert call(httpd, "POST", "/api/control", {"action": "kick", "player": b["id"]}, headers=host)[0] == 200
    _, state, _ = call(httpd, "GET", "/api/state", headers={"X-Player-Token": b["token"]})
    assert "me" not in state
    assert call(httpd, "POST", "/api/leave", {}, headers={"X-Player-Token": a["token"]})[0] == 200
    assert call(httpd, "GET", "/api/state")[1]["players"] == []


def test_claude_status_is_host_only(server):
    httpd, *_ = server
    assert call(httpd, "GET", "/api/claude")[0] == 403
    status, data, _ = call(httpd, "GET", "/api/claude", headers=host_headers(httpd))
    assert status == 200 and data["logged_in"] is True
