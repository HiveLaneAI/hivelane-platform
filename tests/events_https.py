"""Loopback TLS fixture for the real signed callback request and response path."""

import ipaddress
import ssl
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from hivelane.adapters.mcp import event_webhook
from hivelane.infrastructure import http_transport


def contexts(tmp_path):
    # Ephemeral trust for this one test only. Production TLS validation stays intact.
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    chain = tmp_path / "receiver.pem"
    pem = cert.public_bytes(serialization.Encoding.PEM)
    chain.touch(mode=0o600)
    chain.write_bytes(
        pem
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(chain)
    chain.unlink()
    return server, ssl.create_default_context(cadata=pem.decode())


@contextmanager
def loopback_https(tmp_path, monkeypatch, receive):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Callback paths need not appear in a test log.

        def do_POST(self):
            assert self.path.startswith("/mcp-events/")
            length = int(self.headers["Content-Length"])
            assert 0 < length <= 256 * 1024
            status, response = receive(
                "https://receiver.example.com" + self.path, self.headers, self.rfile.read(length)
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    server_tls, trusted = contexts(tmp_path)
    with HTTPServer(("127.0.0.1", 0), Handler) as server, monkeypatch.context() as patch:
        server.socket = server_tls.wrap_socket(server.socket, server_side=True)

        def connect(target):
            assert target.scheme == "https" and target.netloc == "receiver.example.com"
            local = target._replace(netloc=f"127.0.0.1:{server.server_port}")
            return http_transport.pinned_connection(local, loopback=True)

        patch.setattr(event_webhook, "pinned_connection", connect)
        patch.setattr(
            http_transport, "ssl", SimpleNamespace(create_default_context=lambda: trusted)
        )
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join(timeout=5)
