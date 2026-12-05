"""Secure calls (ATDS): TLS, certificates checked only with --verify-tls."""
import argparse
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest

from wifitcpser import WiFiModem, IP232
from test_flowcontrol import free_port

PAGE = bytes(i * 7 % 251 for i in range(50000)) + b"\xff\x00\xff\x01"


@unittest.skipUnless(shutil.which("openssl"), "needs openssl to make a certificate")
class SecureCalls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir)
        cls.cert, cls.key = (os.path.join(cls.dir, n) for n in ("c.pem", "k.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                        "-keyout", cls.key, "-out", cls.cert], check=True, capture_output=True)

    def host(self, kind):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)

        def run():
            try:
                c, _ = srv.accept()
                if kind == "silent":
                    time.sleep(6)
                elif kind == "plain":
                    c.sendall(b"hello, no TLS here\r\n")
                    time.sleep(1)
                else:
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    ctx.load_cert_chain(self.cert, self.key)
                    c = ctx.wrap_socket(c, server_side=True)
                    self.got = c.recv(100)
                    c.sendall(PAGE)
                c.close()
            except OSError:
                pass
        threading.Thread(target=run, daemon=True).start()
        return srv.getsockname()[1]

    def call(self, kind, verify=False, send=b"", ip232=False):
        modem = WiFiModem(argparse.Namespace(s=0, timeout=2.0, telnet="off", trace=None, n=None,
                                             ssid="HOME", verify_tls=verify, ip232=ip232))
        port = free_port()
        threading.Thread(target=modem.serve, args=("127.0.0.1", port), daemon=True).start()
        for _ in range(100):
            try:
                c = socket.create_connection(("127.0.0.1", port))
                break
            except OSError:
                time.sleep(0.02)
        self.addCleanup(c.close)
        c.settimeout(8)
        c.sendall(b'ATE0\rATDS"127.0.0.1:%d"\r' % self.host(kind))
        out = b""
        while b"CONNECT\r\n" not in out and b"NO CARRIER\r\n" not in out:
            out += c.recv(4096)
        if send and b"CONNECT\r\n" in out:
            c.sendall(IP232.encode(send) if ip232 else send)
            while not out.endswith(b"NO CARRIER\r\n"):
                out += c.recv(65536)
        return out

    def test_page_arrives_whole(self):
        out = self.call("tls", send=b"GET")
        self.assertEqual(self.got, b"GET")
        self.assertIn(b"CONNECT\r\n" + PAGE + b"\r\nNO CARRIER\r\n", out)

    def test_ip232_binary_page(self):
        out = self.call("tls", send=b"GET\xff", ip232=True)
        self.assertEqual(self.got, b"GET\xff")
        self.assertIn(b"\xff\x01", out)
        self.assertIn(b"\xff\x00", out)
        decoded = b"".join(e for e in IP232().feed(out) if isinstance(e, bytes))
        self.assertIn(b"CONNECT\r\n" + PAGE + b"\r\nNO CARRIER\r\n", decoded)

    def test_bad_certificate_refused_when_checking(self):
        out = self.call("tls", verify=True)
        self.assertIn(b"NO CARRIER", out)
        self.assertNotIn(b"CONNECT\r\n", out)

    def test_host_without_tls(self):
        self.assertNotIn(b"CONNECT\r\n", self.call("plain"))

    def test_silent_host(self):
        self.assertNotIn(b"CONNECT\r\n", self.call("silent"))


if __name__ == "__main__":
    unittest.main()
