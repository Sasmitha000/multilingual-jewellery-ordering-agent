"""Force IPv4 for DNS lookups made by this process.

Why: on some networks IPv6 addresses resolve but never connect. Python then waits for
each unreachable IPv6 address in turn (we measured 244 s for one request) before it falls
back to IPv4, whereas curl falls back almost instantly. Restricting lookups to IPv4 makes
requests take ~2 s. Disable with FORCE_IPV4=0 if you are on an IPv6-only network.
"""
import os
import socket

if os.environ.get("FORCE_IPV4", "1") != "0" and not getattr(socket, "_ipv4_forced", False):
    _orig_getaddrinfo = socket.getaddrinfo

    def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
        return _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = _ipv4_only
    socket._ipv4_forced = True
