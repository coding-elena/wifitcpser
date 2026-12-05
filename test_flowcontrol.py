"""XON/XOFF flow control, as Zimodem does it: ATF / AT&K / ATDX."""
import argparse
import socket
import threading
import time
import unittest

from wifitcpser import WiFiModem, OUT_BUFSIZE, IP232

XON, XOFF = b"\x11", b"\x13"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Remote:
    """A host to dial: keeps what it receives, sends what it is told."""

    def __init__(self):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.port = self.server.getsockname()[1]
        self.conn = None
        self.got = bytearray()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        self.conn, _ = self.server.accept()
        while True:
            try:
                data = self.conn.recv(4096)
            except OSError:
                return
            if not data:
                return
            self.got += data

    def send(self, data):
        while self.conn is None:
            time.sleep(0.01)
        self.conn.sendall(data)


class FlowControl(unittest.TestCase):
    ip232 = False
    def setUp(self):
        args = argparse.Namespace(s=0, timeout=2.0, telnet="off",
                                  trace=None, n=None, ssid="HOME", ip232=self.ip232)
        self.modem = WiFiModem(args)
        port = free_port()
        threading.Thread(target=self.modem.serve, args=("127.0.0.1", port),
                         daemon=True).start()
        for _ in range(100):
            try:
                self.c = socket.create_connection(("127.0.0.1", port))
                break
            except OSError:
                time.sleep(0.05)
        self.c.settimeout(0.3)
        self.read()                       # the banner
        self.cmd(b"ATE0")

    def tearDown(self):
        self.c.close()

    def read(self, quiet=0.3):
        out = bytearray()
        while True:
            try:
                data = self.c.recv(65536)
            except socket.timeout:
                return bytes(out)
            if not data:
                return bytes(out)
            out += data
            self.c.settimeout(quiet)

    def cmd(self, line):
        self.c.sendall(line + b"\r")
        return self.read()

    def dial(self, how, remote):
        self.assertIn(b"CONNECT", self.cmd(b"ATD" + how + b"127.0.0.1:%d" % remote.port))

    def test_command_results(self):
        self.assertIn(b"OK", self.cmd(b"ATF1"))
        self.assertIn(b"OK", self.cmd(b"ATF4"))
        self.assertIn(b"ERROR", self.cmd(b"ATF5"))
        self.assertIn(b"OK", self.cmd(b"AT&K4"))
        self.assertIn(b"OK", self.cmd(b"AT&K0"))
        self.assertIn(b"ERROR", self.cmd(b"AT&K5"))     # Zimodem refuses 5 and 6
        self.assertIn(b"ERROR", self.cmd(b"AT&K6"))

    def test_xoff_holds_command_mode(self):
        self.cmd(b"ATF1")
        self.c.sendall(XOFF + b"AT\r")
        self.assertEqual(self.read(), b"")
        self.c.sendall(XON)
        self.assertIn(b"OK", self.read())

    def test_without_flow_control_bytes_are_commands(self):
        self.c.sendall(XOFF + b"AT\r")    # ATF4: $13 is just dropped by the parser
        self.assertIn(b"OK", self.read())

    def test_atdx_holds_and_releases(self):
        remote = Remote()
        self.dial(b"X", remote)
        self.c.sendall(b"a" + XOFF + b"b" + XON + b"c")
        time.sleep(0.2)
        self.assertEqual(bytes(remote.got), b"abc")   # taken by the modem
        self.c.sendall(XOFF)
        time.sleep(0.1)
        remote.send(b"held")
        self.assertEqual(self.read(), b"")
        self.c.sendall(XON)
        self.assertEqual(self.read(), b"held")

    def test_xoff_stops_reading_the_host(self):
        remote = Remote()
        self.dial(b"X", remote)
        self.c.sendall(XOFF)
        time.sleep(0.1)
        threading.Thread(target=remote.send, args=(b"x" * 200000,), daemon=True).start()
        time.sleep(0.5)
        self.assertLessEqual(len(self.modem.throttle.queue), OUT_BUFSIZE)
        self.c.sendall(XON)
        got = bytearray()
        self.c.settimeout(2)
        while len(got) < 200000:
            data = self.c.recv(65536)
            self.assertTrue(data)
            got += data
        self.assertEqual(bytes(got), b"x" * 200000)    # nothing lost

    def test_plain_dial_ignores_atf1(self):
        # Zimodem: the call's own flags decide; ATF1 alone gives none
        self.cmd(b"ATF1")
        remote = Remote()
        self.dial(b"", remote)
        self.c.sendall(b"a" + XOFF + b"b" + XON)
        time.sleep(0.2)
        self.assertEqual(bytes(remote.got), b"a\x13b\x11")
        remote.send(b"flows")
        self.assertEqual(self.read(), b"flows")

    def test_atd5_uses_phonebook_entry_5_not_entry_1(self):
        remote = Remote()
        self.modem.phonebook = {"5": "127.0.0.1:%d" % remote.port}
        self.assertIn(b"CONNECT", self.cmd(b"ATD5"))


class IP232FlowControl(FlowControl):
    ip232 = True

    def test_binary_and_dtr(self):
        remote = Remote()
        self.c.sendall(b"\xff")
        self.c.sendall(b"\x01")
        self.dial(b"", remote)
        self.c.sendall(IP232.encode(b"A\xffB"))
        time.sleep(0.2)
        self.assertEqual(bytes(remote.got), b"A\xffB")
        remote.send(b"C\xffD")
        self.assertEqual(self.read(), b"C\xff\xffD")
        self.c.sendall(b"\xff")
        self.c.sendall(b"\x00")
        self.assertIn(b"\xff\x00", self.read())
        self.assertIsNone(self.modem.remote)


if __name__ == "__main__":
    unittest.main()
