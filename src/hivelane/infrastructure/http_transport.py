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
    ips = [ipaddress.ip_address(item[4][0]) for item in addresses]
    if not ips or any(
        # Python also marks multicast and some reserved/site-local ranges global.
        (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or (ip.version == 6 and ip.is_site_local)
        )
        and not (loopback and ip.is_loopback)
        for ip in ips
    ):
        raise ForbiddenAddress("Endpoint resolved to a forbidden address")
    connection = http.client.HTTPConnection(parsed.hostname, port, timeout=10)
    sock = socket.create_connection((str(ips[0]), port), timeout=10)
    if parsed.scheme == "https":
        try:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parsed.hostname)
        except BaseException:
            sock.close()
            raise
    connection.sock = sock
    return connection
