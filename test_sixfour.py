"""SIXFOUR profile: incoming calls and the serial speed."""
import argparse
import re
import socket
import threading
import time
import unittest
from unittest import mock

import wifitcpser
from wifitcpser import WiFiModem
from test_flowcontrol import Remote, free_port


class SixFour(unittest.TestCase):
    ip232 = False

    def start(self, ring=0.4, switch=0.3, **kw):
        for name, value in (("RING_SECONDS", ring), ("SWITCH_SECONDS", switch), ("DOT_SECONDS", 0.01)):
            patch = mock.patch.object(wifitcpser, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.port = free_port()
        args = dict(profile="sixfour", s=0, timeout=1.0, telnet="auto", trace=None, n=None,
                    ssid="HOME", ip232=self.ip232, listen=self.port)
        args.update(kw)
        self.modem = WiFiModem(argparse.Namespace(**args))
        serial = free_port()
        threading.Thread(target=self.modem.serve, args=("127.0.0.1", serial), daemon=True).start()
        for _ in range(100):
            try:
                self.c = socket.create_connection(("127.0.0.1", serial))
                break
            except OSError:
                time.sleep(0.02)
        self.addCleanup(self.c.close)
        self.got = b""
        self.escape = False
        self.carrier = []
        if not self.modem.wrong_speed:
            self.c.sendall(b"noise\r")                    # a RETURN wakes the card
            self.banner = self.until(b"OK\r\n")
            self.cmd(b"ATE0")

    def read(self, seconds):
        """What comes in that time."""
        end, out = time.time() + seconds, b""
        while time.time() < end:
            self.c.settimeout(max(0.01, end - time.time()))
            try:
                data = self.c.recv(4096)
            except socket.timeout:
                break
            if not data:
                break
            out += self.decode(data) if self.ip232 else data
        return out

    def decode(self, data):
        """Take the carrier news out, undouble $FF."""
        out = bytearray()
        for b in data:
            if self.escape:
                self.escape = False
                if b == 255:
                    out.append(b)
                else:
                    self.carrier.append(b)
            elif b == 255:
                self.escape = True
            else:
                out.append(b)
        return bytes(out)

    def until(self, text, timeout=5):
        """Read up to `text`; the rest waits for the next call."""
        end = time.time() + timeout
        while text not in self.got:
            self.assertLess(time.time(), end, f"no {text!r} in {self.got!r}")
            self.got += self.read(0.05)
        i = self.got.index(text) + len(text)
        out, self.got = self.got[:i], self.got[i:]
        return out

    def cmd(self, line, end=b"OK\r\n"):
        self.c.sendall(line + b"\r")
        return self.until(end)

    def call(self):
        for _ in range(100):
            try:
                s = socket.create_connection(("127.0.0.1", self.port))
                break
            except OSError:
                time.sleep(0.02)
        self.addCleanup(s.close)
        s.settimeout(5)
        return s

    @staticmethod
    def rest(s):
        out = b""
        while True:
            data = s.recv(4096)
            if not data:
                return out
            out += data

    def test_line_closed_and_opened_again(self):
        for _ in range(5):
            self.start()
            at = self.c.getpeername()
            self.c.sendall(b"AT\xff\x00" if self.ip232 else b"AT")
            self.c.close()
            self.c = socket.create_connection(at)
            self.addCleanup(self.c.close)
            self.got = b""
            self.escape = False
            self.assertNotIn(b"BUSY", self.read(0.1))
            self.modem.cmdbuf.clear()
            self.assertEqual(self.cmd(b"AT")[-6:], b"\r\nOK\r\n")
            # a real second machine is still refused
            other = socket.create_connection(at)
            other.settimeout(5)
            self.assertEqual(self.rest(other), b"\r\nBUSY\r\n")
            other.close()

    def test_ring_and_answer(self):
        self.start()
        self.assertIn(b"1", self.cmd(b"ATS0?"))          # on from the factory
        self.cmd(b"ATS0=0")
        s = self.call()
        self.assertEqual(self.until(b"RING\r\n"), b"\r\nRING\r\n")
        self.until(b"RING\r\n")                          # again
        self.assertIn(b"\r\nCONNECT 9600\r\n", self.cmd(b"ATA", b"CONNECT 9600\r\n"))
        s.sendall(b"hello\xff")
        self.until(b"hello\xff")
        self.c.sendall(b"hi")
        self.assertEqual(s.recv(10), b"hi")
        s.close()
        self.assertRegex(self.until(b")\r\n"), rb"\r\nNO CARRIER \(00:00:0\d\)\r\n$")
        if self.ip232:
            self.assertEqual(self.carrier, [0, 1, 0])
        self.call()                                      # and the next one
        self.until(b"RING\r\n")

    def test_four_rings_then_busy(self):
        self.start(ring=0.2)
        self.cmd(b"ATS0=0")
        self.cmd(b"AT$BM=Not now")
        s = self.call()
        # without a call, the time since the card was switched on
        self.assertRegex(self.rest(s), rb"^Not now\r\nCURRENT CALL LENGTH: 00:00:0\d\r\n\r\n$")
        self.got += self.read(0.5)
        self.assertEqual(self.got.count(b"RING\r\n"), 4)
        self.assertIn(b"ERROR", self.cmd(b"ATA", b"ERROR\r\n"))   # nobody there any more

    def test_auto_answer(self):
        self.start()
        s = self.call()
        self.assertIn(b"\r\nRING 127.0.0.1\r\n\r\nCONNECT 9600\r\n", self.until(b"CONNECT 9600\r\n"))
        s.sendall(b"hello")
        self.until(b"hello")

    def test_second_caller_is_busy(self):
        self.start()
        first = self.call()
        self.until(b"CONNECT 9600\r\n")
        self.got = b""
        self.assertRegex(self.rest(self.call()),
                         rb"^SORRY, SYSTEM IS.*\r\nCURRENT CALL LENGTH: 00:00:0\d\r\n\r\n$")
        self.assertNotIn(b"RING", self.got + self.read(0.3))      # the machine sees nothing
        first.sendall(b"still here")
        self.until(b"still here")

    def test_hang_up_by_the_machine(self):
        self.start()
        s = self.call()
        self.until(b"CONNECT 9600\r\n")
        time.sleep(1.1)
        self.c.sendall(b"+++")
        self.until(b"OK\r\n")
        self.assertRegex(self.cmd(b"ATH", b")\r\n"), rb"NO CARRIER \(00:00:0\d\)")
        self.assertEqual(self.rest(s), b"+++")      # it is sent on, too

    def test_no_calls_without_wifi(self):
        self.start(ssid="")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.port), timeout=1)
        self.modem.current_ssid, self.modem.wifi_connected = "HOME", True   # ATC1
        self.call()
        self.until(b"RING")
        self.cmd(b"ATC0")
        time.sleep(0.2)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.port), timeout=1)

    def test_failed_dial(self):
        self.start()
        port = free_port()
        self.assertEqual(self.cmd(b"ATDT 127.0.0.1:%d" % port, b"NO ANSWER\r\n"),
                         b"\r\nDIALING 127.0.0.1:%d\r\n\r\nNO ANSWER\r\n" % port)

    def test_other_profiles_do_not_listen(self):
        m = WiFiModem(argparse.Namespace(s=None, timeout=1, telnet="off", trace=None, n=None, ssid="HOME"))
        m.update_listener()
        self.assertIsNone(m.listener)

    def test_speed_change(self):
        self.start()
        self.assertIn(b"9600", self.cmd(b"AT$SB?", b"9600\r\n"))
        for bad in (b"600", b"0", b"fast", b""):
            self.cmd(b"AT$SB=" + bad, b"ERROR\r\n")
        self.assertNotIn(b"SWITCHING", self.cmd(b"AT$SB=9600"))   # it is already
        t = time.time()
        out = self.cmd(b"AT$SB=1200")
        self.assertGreater(time.time() - t, 0.29)
        self.assertIn(b"SWITCHING SERIAL PORT TO 1200 IN 0 SECONDS\r\n\r\nOK\r\n", out)
        self.cmd(b"AT$SB?", b"1200\r\n")

    def test_speed_change_changes_the_pace(self):
        self.start(s=38400)
        self.cmd(b"AT$SB=300")
        self.assertEqual((self.modem.baud, self.modem.throttle.cps), (300, 30.0))

    def test_garbage_until_the_speed_is_set(self):
        self.start(wrong_speed="garbage")
        banner = self.read(0.3)
        self.c.sendall(b"AT\r")
        answer = self.read(0.3)
        self.assertEqual(banner, b"")
        self.assertTrue(answer)
        self.assertTrue(all(b >= 128 for b in answer))
        self.c.sendall(b"AT$SB=9600\r")                  # the speed the card has, too
        self.until(b"\r\nOK\r\n")
        self.cmd(b"AT")

    def test_silence_until_the_speed_is_set(self):
        self.start(wrong_speed="silent")
        self.c.sendall(b"AT\r")
        self.assertEqual(self.read(0.4), b"")
        self.c.sendall(b"AT$SB=9600\r")
        self.until(b"\r\nOK\r\n")
        self.assertIn(b"AT", self.cmd(b"AT"))


    def test_power_on(self):
        self.start()
        self.assertRegex(self.banner, rb"^\r\nWIFI SIXFOUR BUILD 20160621182048 BY @PAULRICKARDS\r\n"
                                      rb"BASED ON GITHUB.COM/JSALIN/ESP8266_MODEM\r\n\nCONNECTING TO SSID HOME\.\.\r\n"
                                      rb"CONNECTED TO HOME\r\nIP ADDRESS: [\d.]+\r\n\r\nOK\r\n$")

    def test_power_on_without_a_network(self):
        self.start(ssid="")
        self.assertTrue(self.banner.endswith(b"MODEM\r\nCONFIGURE SSID AND PASSWORD. TYPE AT? FOR HELP.\r\n\r\nOK\r\n"))
        for line in (b"AT$SSID=NOWHERE", b"AT$PASS=x"):
            self.assertEqual(self.cmd(line), b"\r\n\r\nOK\r\n")
        with mock.patch.object(self.modem, "read_wifi_list", lambda: [("HOME", "-55", "*")]):
            self.assertIn(b"NOWHERE" + b"." * 20 + b"\r\nCOULD NOT CONNET TO NOWHERE\r\n\r\nOK", self.cmd(b"ATC1"))
        self.assertIn(b"NO ANSWER", self.cmd(b"ATDT127.0.0.1", b"ANSWER\r\n"))

    def test_one_command_per_line(self):
        self.start()
        for bad in (b"ATQ0", b"ATI0", b"ATS2?", b"ATL", b"ATD", b"ATA", b"ATO", b"hello", b"AT$SB=600"):
            self.assertEqual(self.cmd(bad, b"ERROR\r\n"), b"\r\n\r\nERROR\r\n")
        self.cmd(b"ATE0V1")                               # only the E0 counts
        self.assertEqual(self.cmd(b"ATNET?"), b"\r\n0\r\n\r\nOK\r\n")
        self.assertEqual(self.cmd(b"AT&K?"), b"\r\n\r\n0\r\n\r\nOK\r\n")
        self.assertEqual(self.cmd(b"ATV0", b"0\r\n"), b"\r\n\r\n0\r\n")

    def test_settings_are_saved(self):
        self.start()
        self.cmd(b"AT&Z7=example.org:23")
        self.cmd(b"AT&W")
        self.cmd(b"AT&Z7=")
        self.cmd(b"AT$SB=57600")
        out = self.cmd(b"AT&V", b"PRESS SPACE")
        self.assertIn(b"BAUD: 57600\r\nSSID: HOME\r\n", out)
        self.assertIn(b"E0 V1 &K0 &P1 NET0 PET0 S0:1 \r\nSPEED DIAL:\r\n0: bbs.fozztexx.com:23\r\n", out)
        self.assertIn(b"7: \r\n", out)
        self.c.sendall(b"x ")
        out = self.until(b"OK\r\n")
        self.assertTrue(out.startswith(b"\rSTORED PROFILE:\r\nBAUD: 9600\r\n"), out)
        self.assertIn(b"7: example.org:23\r\n", out)
        self.cmd(b"ATZ")
        self.assertIn(b"example.org:23", self.cmd(b"AT&Z7?"))
        self.cmd(b"AT$RB")                                # as if switched off and on
        time.sleep(0.1)
        self.c.sendall(b"AT")
        self.assertEqual(self.read(0.2), b"")
        self.c.sendall(b"\r")
        self.assertIn(b"CONNECTED TO HOME", self.until(b"OK\r\n"))

    def test_escape_and_lost_call(self):
        self.start()
        remote = Remote()
        self.assertIn(b"\r\nCONNECT 9600\r\n", self.cmd(b"ATDT127.0.0.1:%d" % remote.port, b"CONNECT 9600\r\n"))
        self.c.sendall(b"a+++")                           # no silence needed before it
        self.until(b"\r\nOK\r\n")
        self.assertEqual(bytes(remote.got), b"a+++")
        remote.send(b"bye\xff\xfb\x01")                    # ATNET0: telnet passes
        remote.conn.shutdown(socket.SHUT_RDWR)
        self.assertEqual(self.read(0.4), b"")             # seen only after ATO
        out = self.cmd(b"ATO", b")\r\n")
        self.assertRegex(out, rb"CONNECT 9600\r\nbye\xff\xfb\x01\r\nNO CARRIER \(00:00:0\d\)\r\n$")

    def test_dtr_does_nothing(self):
        self.start()
        self.call()
        self.until(b"CONNECT 9600\r\n")
        self.modem.dtr = True
        self.modem.set_dtr(False)
        self.assertIsNotNone(self.modem.remote)

    def test_http_get(self):
        self.start()
        remote = Remote()
        self.cmd(b"ATGEThttp://127.0.0.1:%d/a?b" % remote.port, b"CONNECT 9600\r\n")
        time.sleep(0.2)
        self.assertEqual(bytes(remote.got), b"GET /a?b HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        remote.send(b"HTTP/1.1 200 OK\r\n\r\nhi")
        self.until(b"HTTP/1.1 200 OK\r\n\r\nhi")          # the headers too
        remote.conn.shutdown(socket.SHUT_RDWR)
        self.until(b")\r\n")
        self.cmd(b"ATGEThttps://127.0.0.1/", b")\r\n")       # no https: no host

    def test_help_waits_for_space(self):
        self.start()
        self.assertIn(b"384,576,1152)*100\r\nPRESS SPACE", self.cmd(b"AT?", b"SPACE"))
        self.c.sendall(b" ")
        self.assertTrue(self.until(b"OK\r\n").startswith(b"\rFLOW CONTROL..:"))


class SixFourIP232(SixFour):
    ip232 = True


if __name__ == "__main__":
    unittest.main()
