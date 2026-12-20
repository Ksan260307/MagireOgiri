import pytest

from magireogiri import qr


def test_size_and_finder_patterns():
    modules = qr.encode("http://192.168.10.20:8780/")
    size = len(modules)
    assert size == 25  # 型番 2
    for x0, y0 in ((0, 0), (size - 7, 0), (0, size - 7)):
        assert all(modules[y0][x0 + i] for i in range(7))  # 外枠の上辺
        assert all(modules[y0 + 2 + dy][x0 + 2 + dx] for dy in range(3) for dx in range(3))  # 中心の黒
        assert not modules[y0 + 1][x0 + 1]
    assert modules[size - 8][8]  # いつも黒のモジュール


def test_version_grows_with_length():
    assert len(qr.encode("a" * 84, "M")) == 4 * 5 + 17  # 型番 5-M のバイト数の上限ちょうど
    assert len(qr.encode("a" * 85, "M")) == 4 * 6 + 17
    with pytest.raises(qr.QrError):
        qr.encode("a" * 400, "M")


def test_svg():
    svg = qr.to_svg("http://192.168.10.20:8780/")
    assert svg.startswith("<svg") and 'viewBox="0 0 33 33"' in svg


@pytest.mark.parametrize("ecc", ["L", "M", "Q", "H"])
@pytest.mark.parametrize("length", [1, 24, 60, 120])
def test_matches_reference_library(ecc, length):
    qrcode = pytest.importorskip("qrcode")
    import qrcode.util

    levels = {
        "L": qrcode.constants.ERROR_CORRECT_L,
        "M": qrcode.constants.ERROR_CORRECT_M,
        "Q": qrcode.constants.ERROR_CORRECT_Q,
        "H": qrcode.constants.ERROR_CORRECT_H,
    }
    text = ("http://192.168.10.20:8780/?" + "abcdefghij" * 20)[:length]
    try:
        auto = qr.encode(text, ecc)
    except qr.QrError:
        pytest.skip("型番 10 を超える")
    version = (len(auto) - 17) // 4
    for mask in range(8):
        ref = qrcode.QRCode(version=version, error_correction=levels[ecc], mask_pattern=mask, border=0)
        ref.add_data(qrcode.util.QRData(text.encode(), mode=qrcode.util.MODE_8BIT_BYTE))
        ref.make(fit=False)
        assert [[bool(v) for v in row] for row in ref.modules] == qr.encode(text, ecc, version=version, mask=mask)
