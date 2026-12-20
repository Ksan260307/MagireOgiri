from magireogiri import server
from magireogiri.netutil import is_loopback, lan_problem


def test_lan_problem():
    assert lan_problem("192.168.10.20", "0.0.0.0") is None
    assert "169.254.59.172" in lan_problem("169.254.59.172", "0.0.0.0")  # IP の重複などで Windows が仮のアドレスにしたとき
    assert "つながっていない" in lan_problem("127.0.0.1", "0.0.0.0")
    assert "--bind 127.0.0.1" in lan_problem("127.0.0.1", "127.0.0.1")


def test_join_url_follows_network_changes(monkeypatch):
    app = server.App(controller=None, join_url="http://127.0.0.1/", bind="0.0.0.0", port=8780)
    monkeypatch.setattr(server, "lan_ip", lambda: "169.254.59.172")
    url, svg, problem = app.join_info()
    assert url == "http://169.254.59.172:8780/" and problem
    monkeypatch.setattr(server, "lan_ip", lambda: "192.168.10.20")  # ネットワークを直したら、起動し直さなくても変わる
    url, new_svg, problem = app.join_info()
    assert url == "http://192.168.10.20:8780/" and problem is None and new_svg != svg


def test_fixed_bind_keeps_url():
    app = server.App(controller=None, join_url="http://127.0.0.1:8780/", bind="127.0.0.1", port=8780)
    url, _, problem = app.join_info()
    assert url == "http://127.0.0.1:8780/" and "--bind" in problem


def test_is_loopback():
    assert is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("::ffff:127.0.0.1")
    assert not is_loopback("192.168.10.20") and not is_loopback("nonsense")
