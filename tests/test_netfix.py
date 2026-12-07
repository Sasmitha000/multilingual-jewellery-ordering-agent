import socket

import assistant.config  # noqa: F401  (importing config applies the IPv4 fix)


def test_dns_lookups_are_ipv4_only():
    infos = socket.getaddrinfo("localhost", 80)
    assert infos and all(i[0] == socket.AF_INET for i in infos)
