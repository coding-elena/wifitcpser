"""Focused regression tests for the lightweight Telnet stream filter."""
import unittest

from wifitcpser import (
    IP232, TelnetFilter, IAC, DONT, DO, WONT, WILL, SB, SE, OPT_ECHO, OPT_SGA,
)


class TelnetFilterTests(unittest.TestCase):
    def test_plain_data_passes_unchanged(self):
        filt = TelnetFilter()
        payload = b"Welcome to the BBS\r\n\x00\x7f"
        self.assertEqual(filt.feed(payload), (payload, b""))

    def test_supported_and_unsupported_negotiation(self):
        filt = TelnetFilter()
        data = bytes([
            IAC, DO, OPT_SGA,
            IAC, WILL, OPT_ECHO,
            IAC, DO, OPT_ECHO,
            IAC, WILL, 99,
        ])
        out, reply = filt.feed(data)
        self.assertEqual(out, b"")
        self.assertEqual(reply, bytes([
            IAC, WILL, OPT_SGA,
            IAC, DO, OPT_ECHO,
            IAC, WONT, OPT_ECHO,
            IAC, DONT, 99,
        ]))

    def test_negotiation_can_be_split_at_every_boundary(self):
        command = bytes([IAC, WILL, OPT_ECHO])
        expected_reply = bytes([IAC, DO, OPT_ECHO])
        for split in range(len(command) + 1):
            with self.subTest(split=split):
                filt = TelnetFilter()
                first_out, first_reply = filt.feed(command[:split])
                second_out, second_reply = filt.feed(command[split:])
                self.assertEqual(first_out + second_out, b"")
                self.assertEqual(first_reply + second_reply, expected_reply)

    def test_subnegotiation_is_removed_even_when_fragmented(self):
        filt = TelnetFilter()
        first = bytes([IAC, SB, 24, 1]) + b"ANSI"
        second = bytes([IAC])
        third = bytes([SE]) + b"READY"
        self.assertEqual(filt.feed(first), (b"", b""))
        self.assertEqual(filt.feed(second), (b"", b""))
        self.assertEqual(filt.feed(third), (b"READY", b""))

    def test_escaped_iac_becomes_one_data_byte(self):
        filt = TelnetFilter()
        self.assertEqual(filt.feed(b"A" + bytes([IAC, IAC]) + b"B"),
                         (b"A" + bytes([IAC]) + b"B", b""))

    def test_multiple_commands_and_data_in_one_read(self):
        filt = TelnetFilter()
        stream = (b"Hi" + bytes([IAC, DO, OPT_SGA]) + b"there" +
                  bytes([IAC, WILL, OPT_ECHO]) + b"!")
        out, reply = filt.feed(stream)
        self.assertEqual(out, b"Hithere!")
        self.assertEqual(reply, bytes([
            IAC, WILL, OPT_SGA, IAC, DO, OPT_ECHO,
        ]))

    def test_dont_and_wont_do_not_generate_replies(self):
        filt = TelnetFilter()
        stream = bytes([IAC, DONT, OPT_SGA, IAC, WONT, OPT_ECHO])
        self.assertEqual(filt.feed(stream), (b"", b""))


class IP232Tests(unittest.TestCase):
    def test_fragmented_controls_and_data(self):
        for split in range(9):
            wire = b"A\xff\x01B\xff\xff\xff\x00"
            codec = IP232()
            events = list(codec.feed(wire[:split])) + list(codec.feed(wire[split:]))
            self.assertEqual([e for e in events if isinstance(e, bool)], [True, False])
            self.assertEqual(b"".join(e for e in events if isinstance(e, bytes)), b"AB\xff")
            self.assertEqual(events[0], b"A")
            self.assertIs(events[-1], False)

    def test_all_bytes(self):
        payload = bytes(range(256))
        codec = IP232()
        events = [event for b in IP232.encode(payload) for event in codec.feed(bytes([b]))]
        self.assertEqual(b"".join(events), payload)

    def test_new_session(self):
        codec = IP232()
        self.assertEqual(list(codec.feed(b"\xff")), [])
        self.assertEqual(list(IP232().feed(b"A")), [b"A"])


if __name__ == "__main__":
    unittest.main()
