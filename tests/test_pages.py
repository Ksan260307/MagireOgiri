import re
import sys
from pathlib import Path

import pytest

from magireogiri import qr
from magireogiri.cli import build_parser
from tests.test_server import call, host_headers, server  # noqa: F401 - fixture

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import build_pages  # noqa: E402

PAGES = "https://someone.github.io/MagireOgiri/"
ORIGIN = {"Origin": "https://someone.github.io"}
EVIL = {"Origin": "https://evil.example"}


@pytest.fixture
def pages_server(server):  # noqa: F811
    httpd, app, *_ = server
    app.pages_url, app.pages_origin = PAGES, ORIGIN["Origin"]
    return httpd, app


def test_only_the_pages_origin_may_read(pages_server):
    httpd, _ = pages_server
    for path in ("/api/info", "/api/state", "/api/host/session", "/api/history/none"):
        assert call(httpd, "GET", path, headers=ORIGIN)[2]["access-control-allow-origin"] == ORIGIN["Origin"]
        assert "access-control-allow-origin" not in call(httpd, "GET", path, headers=EVIL)[2]
        assert "access-control-allow-origin" not in call(httpd, "GET", path)[2]


def test_preflight_and_post(pages_server):
    httpd, app = pages_server
    status, _, headers = call(httpd, "OPTIONS", "/api/join", headers=ORIGIN)
    assert status == 204 and "X-Player-Token" in headers["access-control-allow-headers"]
    assert call(httpd, "OPTIONS", "/api/join", headers=EVIL)[0] == 403
    assert call(httpd, "OPTIONS", "/api/join", headers=ORIGIN, host="evil.example")[0] == 403
    assert call(httpd, "POST", "/api/join", {"name": "a"}, headers=ORIGIN)[0] == 200
    assert call(httpd, "POST", "/api/join", {"name": "b"}, headers=EVIL)[0] == 403
    # Pages からでも、親画面の合言葉がなければ進行できない
    assert call(httpd, "POST", "/api/control", {"action": "start"}, headers=ORIGIN)[0] == 403
    assert call(httpd, "GET", "/api/host/session", headers=ORIGIN, host="192.168.10.20:8780")[0] == 403


def test_pages_can_be_turned_off(server):  # noqa: F811
    httpd, *_ = server
    assert call(httpd, "OPTIONS", "/api/join", headers=ORIGIN)[0] == 403
    assert call(httpd, "POST", "/api/join", {"name": "a"}, headers=ORIGIN)[0] == 403
    assert "access-control-allow-origin" not in call(httpd, "GET", "/api/info", headers=ORIGIN)[2]
    assert call(httpd, "GET", "/api/host/session")[1]["pages_join_url"] == ""


def test_pages_join_url_and_qr(pages_server):
    httpd, app = pages_server
    assert host_headers(httpd)
    url = call(httpd, "GET", "/api/host/session")[1]["pages_join_url"]
    assert url == PAGES + "#server=127.0.0.1:1"
    assert call(httpd, "GET", "/api/qr.svg?for=pages")[1] == qr.to_svg(url).encode("utf-8")
    assert call(httpd, "GET", "/api/qr.svg")[1] == qr.to_svg(app.join_url).encode("utf-8")


def test_pages_url_option():
    parse = build_parser().parse_args
    assert parse(["serve", "--pages-url", "https://a.example/x"]).pages_url == "https://a.example/x/"
    assert parse(["serve", "--pages-url", ""]).pages_url == ""
    with pytest.raises(SystemExit):
        parse(["serve", "--pages-url", "http://a.example/"])


def test_build(tmp_path):
    build_pages.build(tmp_path)
    for name in ("index.html", "host.html", "history.html"):
        html = (tmp_path / name).read_text(encoding="utf-8")
        assert html.index("common.js") < html.index("pages.js")
        for ref in re.findall(r'(?:src|href)="(static/[^"]+)"', html):
            assert (tmp_path / ref).is_file(), ref
        # 絶対パスのリンクは pages.js が書きかえるもの（data-page つき）だけ
        for tag in re.findall(r"<[^>]+(?:src|href)=\"/[^>]*>", html):
            assert "data-page" in tag, tag
