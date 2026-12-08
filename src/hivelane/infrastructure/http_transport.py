"""Open a direct connection to a checked address, retaining hostname verification."""

import http.client
import ipaddress
import socket
import ssl


class ForbiddenAddress(ValueError):
    pass


def pinned_connection(parsed, *, loopback=False):
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    ips = list(dict.fromkeys(item[4][0] for item in addresses))
    if not ips or any(
        not ipaddress.ip_address(ip).is_global
        and not (loopback and ipaddress.ip_address(ip).is_loopback)
        for ip in ips
    ):
        raise ForbiddenAddress("Endpoint resolved to a forbidden address")
    connection = http.client.HTTPConnection(parsed.hostname, port, timeout=10)
    sock = socket.create_connection((ips[0], port), timeout=10)
    if parsed.scheme == "https":
        try:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parsed.hostname)
        except BaseException:
            sock.close()
            raise
    connection.sock = sock
    return connection
