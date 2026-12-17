"""The zimodem and ultimate64 profiles, byte for byte as their firmware."""
import argparse
import socket
import threading
import time
import unittest
from unittest import mock

import wifitcpser
from wifitcpser import DO, DONT, IAC, SB, SE, WILL, WONT, SixFourTelnet, WiFiModem, ZimodemTelnet, crc8
from test_flowcontrol import Remote, free_port


class Card(unittest.TestCase):
    profile = None

    def start(self, **kw):
        patch = mock.patch.object(wifitcpser, "DOT_SECONDS", 0.01)
        patch.start()
        self.addCleanup(patch.stop)
        args = dict(profile=self.profile, s=0, timeout=1.0, telnet="auto", trace=None, n=None,
                    ssid="HOME", ip232=False)
        args.update(kw)
        self.modem = WiFiModem(argparse.Namespace(**args))
        nets = [("HOME", "-55", "*"), ("PUBLIC", "-80", "")]
        patch = mock.patch.object(self.modem, "read_wifi_list", lambda: nets)
        patch.start()
        self.addCleanup(patch.stop)
        self.serial = free_port()
        threading.Thread(target=self.modem.serve, args=("127.0.0.1", self.serial), daemon=True).start()
        self.open()

    def open(self):
        for _ in range(100):
            try:
                self.c = socket.create_connection(("127.0.0.1", self.serial))
                break
            except OSError:
                time.sleep(0.02)
        self.addCleanup(self.c.close)

    def read(self, quiet=0.25):
        out = b""
        self.c.settimeout(quiet)
        while True:
            try:
                data = self.c.recv(65536)
            except socket.timeout:
                return out
            if not data:
                return out
            out += data

    def cmd(self, line, quiet=0.25):
        self.c.sendall(line + b"\r")
        return self.read(quiet)

    def check(self, *pairs):
        for line, answer in pairs:
            with self.subTest(line=line):
                self.assertEqual(self.cmd(line), answer)


class Zimodem(Card):
    profile = "zimodem"

    def setUp(self):
        self.start()
        self.banner = self.read()
        self.assertEqual(self.cmd(b"ATE0"), b"ATE0\r\nOK\r\n")      # no line before an answer

    def test_banner_once(self):
        self.assertRegex(self.banner, rb"^\r\nZimodem ESP8266 Firmware v4\.0\.3\r\nsdk=.*\r\ntot=.*\r\n"
                                      rb"CONNECTED TO HOME \(.*\)\r\nREADY\.\r\n$")
        self.assertEqual(self.cmd(b"ATI0"), self.banner + b"OK\r\n")
        self.c.close()                                            # still switched on
        self.open()
        self.assertEqual(self.read(), b"")

    def test_answers(self):
        self.check((b"AT", b"OK\r\n"), (b"hello", b""), (b"xxAT", b"OK\r\n"),
                   (b"ATJ", b"ERROR\r\n"), (b"AT&C1", b"ERROR\r\n"), (b"AT&D2", b"OK\r\n"),
                   (b"ATO", b"ERROR\r\n"), (b"ATH", b"OK\r\n"), (b"ATH0", b"ERROR\r\n"),
                   (b"ATA", b"OK\r\n"), (b"ATI3", b"HOME\r\nOK\r\n"), (b"ATI4", b"4.0.3\r\nOK\r\n"),
                   (b"ATI1", b"ATB9600E0Q0V1X1F4R1S0=1S40=127\r\nOK\r\n"),
                   (b"ATW0", b"HOME (-55)*\r\nPUBLIC (-80) \r\nOK\r\n"),
                   (b"ATR0", b"OK\r"), (b"ATR1V0", b"0\r\n"), (b"ATJ", b"4\r\n"), (b"ATV1Q1", b""),
                   (b"ATQ0", b"OK\r\n"), (b"A/", b"OK\r\n"))

    def test_registers(self):
        self.check((b"ATS0?", b"1\r\nOK\r\n"), (b"ATS12?", b"0\r\nOK\r\n"), (b"ATS12=5", b"OK\r\n"),
                   (b"ATS0=256", b"ERROR\r\n"), (b"ATS62=0S62?", b"0\r\nOK\r\n"), (b"ATS", b"ERROR\r\n"),
                   (b"ATZ", b"OK\r\n"))
        self.modem.echo = False
        self.check((b"ATS62?", b"1\r\nOK\r\n"), (b"ATS41=1&W", b"OK\r\n"), (b"ATS41=0", b"OK\r\n"),
                   (b"ATZ", b"OK\r\n"), (b"ATS41?", b"1\r\nOK\r\n"))

    def test_wifi(self):
        self.check((b'ATW"NOWHERE,x"', b"ERROR\r\n"), (b"ATI2", b"0.0.0.0\r\nOK\r\n"),
                   (b'ATDT"127.0.0.1:1"', b"NO ANSWER\r\n"), (b'ATW"HOME"', b"ERROR\r\n"),
                   (b'ATW"PUBLIC"', b"OK\r\n"), (b"ATI3", b"PUBLIC\r\nOK\r\n"),
                   (b"AT$SSID=HOME", b"OK\r\n"), (b"AT$PASS=secret", b"OK\r\n"))

    def test_phonebook(self):
        self.check((b'ATPT"7=bbs.example.org:23,A board"', b"OK\r\n"),
                   (b"ATP", b"7          t    bbs.example.org:23\r\nOK\r\n"),
                   (b"ATP?", b"7          t    bbs.example.org:23 (A board)\r\nOK\r\n"),
                   (b'ATP"7=DELETE"', b"OK\r\n"), (b"ATD7", b"ERROR\r\n"))

    def test_call(self):
        remote = Remote()
        self.check((b"ATDT127.0.0.1:%d" % free_port(), b"NO ANSWER\r\n"),
                   (b'ATD"127.0.0.1:%d"' % remote.port, b"CONNECT 2\r\n"))     # the second one
        self.assertIsNone(self.modem.telnet)
        time.sleep(1)
        self.c.sendall(b"+++")
        self.assertEqual(self.read(1.3), b"OK\r\n")
        self.assertEqual(bytes(remote.got), b"+++")                           # the host has them
        remote.send(b"late")                                                  # now in packets
        self.assertEqual(self.read(), b"[ 2 4 %d ]\r\nlate" % crc8(b"late"))
        self.check((b"ATO", b"OK\r\n"))
        remote.send(b"again")
        self.assertEqual(self.read(), b"again")
        remote.conn.shutdown(socket.SHUT_RDWR)
        self.assertEqual(self.read(), b"NO CARRIER\r\n")

    def test_plus_without_silence_is_data(self):
        remote = Remote()
        self.cmd(b"ATD127.0.0.1:%d" % remote.port)
        self.c.sendall(b"a+++")
        self.assertEqual(self.read(1.2), b"")
        self.assertTrue(self.modem.data_mode)

    def test_call_lost_in_command_mode(self):
        remote = Remote()
        self.cmd(b"ATD127.0.0.1:%d" % remote.port)
        time.sleep(1)
        self.c.sendall(b"+++")
        self.read(1.3)
        remote.conn.shutdown(socket.SHUT_RDWR)
        self.assertEqual(self.read(), b"NO CARRIER 1\r\n")

    def test_t_is_telnet_on_any_port(self):
        remote = Remote()
        self.assertEqual(self.cmd(b"ATDT127.0.0.1:%d" % remote.port), b"CONNECT 1\r\n")
        remote.send(bytes([IAC, DO, 1, IAC, WILL, 3]) + b"x")
        self.assertEqual(self.read(), b"x")
        self.assertEqual(bytes(remote.got), bytes([IAC, WONT, 1, IAC, DONT, 3]))

    def test_connect_codes(self):
        for setup, answer in ((b"ATX0", b"CONNECT\r\n"), (b"ATX1S41=1", b"CONNECT 9600\r\n"), (b"ATV0", b"12\r\n")):
            remote = Remote()
            self.cmd(setup)
            self.assertEqual(self.cmd(b"ATD127.0.0.1:%d" % remote.port), answer)
            remote.conn.shutdown(socket.SHUT_RDWR)
            self.read()

    def test_dtr(self):
        remote = Remote()
        self.cmd(b"ATD127.0.0.1:%d" % remote.port)
        self.modem.dtr = True
        self.modem.set_dtr(False)
        self.assertIsNotNone(self.modem.remote)
        self.modem.s_registers[63], self.modem.dtr = 2, True
        self.modem.set_dtr(False)
        self.assertIsNone(self.modem.remote)
        self.assertEqual(self.read(), b"NO CARRIER\r\n")


class Ultimate(Card):
    profile = "ultimate64"

    def setUp(self):
        self.start()
        self.assertEqual(self.read(), b"")                         # no banner
        self.assertEqual(self.cmd(b"ATE0"), b"ATE0\r\rOK\r")

    def test_answers(self):
        self.check((b"AT", b"\rOK\r"), (b"hello", b""), (b"xaat", b"\rOK\r"),
                   (b"ATI", b"ULTIMATE-II MODEM EMULATION LAYER\rMADE BY GIDEON\rVERSION V1.1\r"),
                   (b"ATW", b"\rERROR\r"), (b"AT&K0", b"\rERROR\r"), (b"ATE0 V1", b"\rERROR\r"),
                   (b"ATM2E0", b"\rOK\r"), (b"ATA", b""), (b"ATO", b"\rNO CARRIER\r"),
                   (b"ATH", b"\rOK\r"), (b"ATV0", b"\r0\r"), (b"ATQ", b"\r4\r"), (b"ATV1", b"\rOK\r"))

    def test_registers(self):
        self.check((b"ATS2?", b"43\r"), (b"ATS?", b"0\r"), (b"ATS0=3", b"\rOK\r"), (b"ATS0?", b"3\r"),
                   (b"ATS40?", b"0\r"), (b"ATZ", b"\rOK\r"), (b"ATS0?", b"0\r"))

    def test_call(self):
        remote = Remote()
        self.assertEqual(self.cmd(b"ATDT 127.0.0.1:%d" % remote.port), b"\rCONNECT\r")
        self.assertIsNone(self.modem.telnet)
        self.c.sendall(b"a+++")                                    # no silence needed before
        self.assertEqual(self.read(1.3), b"\rOK\r")
        self.assertEqual(bytes(remote.got), b"a+++")
        remote.send(b"still")                                      # relayed all the same
        self.assertEqual(self.read(), b"still")
        self.check((b"ATO", b""))
        self.c.sendall(b"+++")
        self.read(1.3)
        self.check((b"ATH", b"\rOK\r\rNO CARRIER\r"))

    def test_failed_dials(self):
        self.check((b"ATDT127.0.0.1:%d" % free_port(), b"\rNO CARRIER\r"), (b"ATDTno..host:1", b"\rNO ANSWER\r"))
        with mock.patch.object(self.modem, "connect", return_value=True) as connect:
            self.cmd(b"atdt127.0.0.1")
        self.assertEqual(connect.call_args[0][:2], ("127.0.0.1", 80))

    def test_dcd(self):
        self.assertEqual(self.modem.dcd_mode, 0)
        self.assertEqual(WiFiModem(argparse.Namespace(
            profile="ultimate64", s=0, timeout=1, telnet="auto", trace=None, n=None, ssid="", dcd="call")).dcd_mode, 1)


class Telnet(unittest.TestCase):
    def test_zimodem_terminal_type(self):
        for cut in range(12):
            f = ZimodemTelnet()
            data = bytes([IAC, DO, 24, IAC, SB, 24, 1, IAC, SE]) + b"ok" + bytes([IAC, IAC])
            (a, ra), (b, rb) = f.feed(data[:cut]), f.feed(data[cut:])
            self.assertEqual(a + b, b"ok\xff")
            self.assertEqual(ra + rb, bytes([IAC, WILL, 24, IAC, SB, 24, 0]) + b"Zimodem" + bytes([IAC, SE]))

    def test_sixfour(self):
        f = SixFourTelnet()
        self.assertEqual(f.feed(bytes([IAC, DO, 1, IAC, WILL, 3, IAC, IAC, 65])),
                         (b"\xffA", bytes([IAC, WONT, 1, IAC, DO, 3])))


del Card        # (the shared part: no tests of its own)

if __name__ == "__main__":
    unittest.main()
