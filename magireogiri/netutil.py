"""スマホから見える、この PC の家の中のアドレス。"""

from __future__ import annotations

import ipaddress
import socket


def lan_ip() -> str:
    """インターネットへ出るときに使う IPv4 アドレス（実際には何も送らない）。"""
    for target in ("192.0.2.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((target, 9))
                ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
    return "127.0.0.1"


LOCAL_BINDS = ("127.0.0.1", "localhost")


def lan_problem(ip: str, bind: str) -> str | None:
    """スマホからこのアドレスにつながらない理由。問題がなければ None。"""
    if bind in LOCAL_BINDS:
        return "いまはこの PC だけで待ち受けています（--bind 127.0.0.1）。スマホから参加するには、オプションなしで起動し直してください。"
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.is_loopback:
        return "この PC がネットワークにつながっていないようです。Wi-Fi につないでから、このページを読み込み直してください。"
    if addr.is_link_local:
        return (
            f"この PC が Wi-Fi から正しいアドレスをもらえていません（いまのアドレス {ip}）。"
            "IP アドレスがほかの機器と重なっているか、Wi-Fi につながりきっていないときに起こります。"
            "このままではスマホからつながりません。Windows の設定で IP の割り当てを「自動 (DHCP)」にするか、"
            "Wi-Fi につなぎ直してから、このページを読み込み直してください。"
        )
    return None


def is_loopback(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback
