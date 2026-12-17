#!/usr/bin/env python3
"""
C64-WIFI-MODEM-EMU - a tcpser-style Commodore 64 Wi-Fi modem card emulator.

This program is a modem that takes AT commands and calls over the network.
--profile chooses which one. generic, the default, is not a card: it is a
classic Hayes AT modem, with a few commands added for the network (ATW, ATDS,
a phonebook). The others are real Wi-Fi modems: zimodem (Zimodem 4.0.3 on an
ESP8266), sixfour (WiFi SIXFOUR, build 20160621182048) and ultimate64 (the modem of the
Ultimate 64 and Ultimate-II). They answer as the source of their firmware does, for
the commands they share with this program.

The retro computer (or an emulator such as VICE with its RS-232 interface
pointed at this TCP port) talks to this program as if it were the serial
line of a Wi-Fi modem card. AT commands are handled locally; ATD opens an
outgoing TCP connection and relays data both ways, paced at the set baud.

Commands (generic)
  AT                      OK
  ATI  ATI2 ATI3 ATI6     ident / IP / access point / MAC
  ATW                     list Wi-Fi networks (wifi_list.txt)
  ATW"SSID,PASSWORD"      join a network (ATW"SSID" for an open one)
  ATW0                    leave the network
  ATDT host[:port]        dial (also ATD / ATDP, "quoted" hosts, phonebook numbers)
  ATSn?, ATSn=v, ATSn     read or set S-registers (S0, S1, S2, S12, etc.)
  +++  (S12 jiffies)      back to command mode, the call stays up
  ATO                     back to the call
  ATH                     hang up
  ATZ  AT&F               hang up and reset settings
  ATE0/1 ATV0/1 ATQ0/1    echo / word results / quiet
  ATR0/1                  line ending CR / CRLF
  AT&P0/1                 PETSCII off/on for the modem's own messages
  ATF0-4  AT&K0-4         flow control (see below)
  A/                      repeat last command
Several commands can share one line, e.g. ATE0V1Q0 (zimodem and ultimate64
too, but not sixfour). doc/manual.md lists what the cards take.

Flow control, as Zimodem does it: ATF0 RTS/CTS, ATF1 XON/XOFF, ATF2/3
packet modes, ATF4 none (the default); AT&K0-2 none, AT&K3 RTS/CTS, AT&K4
XON/XOFF. The ATF setting applies to command mode. A call has its own: XON/XOFF
only when dialled with the X modifier (ATDX), RTS/CTS with R or when ATF0 is
set; and it replaces the ATF setting until it is changed again. With XON/XOFF,
$13 from the machine (XOFF) holds everything the modem sends it, and $11 (XON)
releases it: both are taken by the modem, never passed on (in PETSCII they are
cursor down and HOME). While held, the remote host is not read, so TCP stops it.
RTS/CTS is accepted and needs nothing here: a TCP serial line carries no RTS,
but VICE stops reading its line while the machine's RTS is off, and the
modem then waits to send, as a modem held by RTS does.
"""
import argparse
import hashlib
import os
import re
import select
import socket
import ssl
import time
from urllib.parse import urlsplit

WIFI_LIST_FILE = "wifi_list.txt"
DEFAULT_PHONEBOOK_FILE = "phonebook.txt"
VERSION = "C64-WIFI-MODEM-EMU V1.3.0"
ZIMODEM_VERSION = "4.0.3"
ZIMODEM_BANNER = [f"Zimodem ESP8266 Firmware v{ZIMODEM_VERSION}",
                  "sdk=2.2.2-dev(38a443e) chipid=1458190 cpu@80",
                  "tot=4096k heap=360k fsize=1907k"]
SIXFOUR_BUILD = "20160621182048"

RESULT_CODES = {"OK": 0, "CONNECT": 1, "RING": 2, "NO CARRIER": 3,
                "ERROR": 4, "BUSY": 7, "NO ANSWER": 8}
# Accepted and ignored, so common terminal init strings don't fail.
IGNORED_COMMANDS = set("BCLMNXY")
IGNORED_AMP = set("CDSW")
# Zimodem's FlowControlType values: ATFn sets n
FCT_RTSCTS, FCT_NORMAL, FCT_AUTOOFF, FCT_MANUAL, FCT_DISABLED = range(5)
XON, XOFF = 0x11, 0x13
# WiFi SIXFOUR, from the source of build 20160621182048
# (github.com/RolandJuno/esp8266_modem)
SIXFOUR_BAUDS = (300, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
SIXFOUR_PORT = 6400           # listens here once it is on the Wi-Fi
SIXFOUR_BUSY = "SORRY, SYSTEM IS CURRENTLY BUSY. PLEASE TRY AGAIN LATER."
SIXFOUR_DIALS = ["bbs.fozztexx.com:23", "cottonwoodbbs.dyndns.org:6502",
                 "borderlinebbs.dyndns.org:6400", "particlesbbs.dyndns.org:6400",
                 "reflections.servebbs.com:23", "", "", "", "", ""]
SIXFOUR_HELP = ("""\
AT COMMAND SUMMARY:
DIAL HOST.....: ATDTHOST:PORT
SPEED DIAL....: ATDSN (N=0-9)
SET SPEED DIAL: AT&ZN=HOST:PORT (N=0-9)
HANDLE TELNET.: ATNETN (N=0,1)
PET MCTERM TR.: ATPETN (N=0,1)
NETWORK INFO..: ATI
HTTP GET......: ATGET<URL>
AUTO ANSWER...: ATS0=N (N=0,1)
SET BUSY MSG..: AT$BM=YOUR BUSY MESSAGE
LOAD NVRAM....: ATZ
SAVE TO NVRAM.: AT&W
SHOW SETTINGS.: AT&V
FACT. DEFAULTS: AT&F
PIN POLARITY..: AT&PN (N=0/INV,1/NORM)
ECHO OFF/ON...: ATE0 / ATE1
VERBOSE OFF/ON: ATV0 / ATV1
SET SSID......: AT$SSID=WIFISSID
SET PASSWORD..: AT$PASS=WIFIPASSWORD
SET BAUD RATE.: AT$SB=N (3,12,24,48,96
                192,384,576,1152)*100""", """\
FLOW CONTROL..: AT&KN (N=0/N,1/HW,2/SW)
WIFI OFF/ON...: ATC0 / ATC1
HANGUP........: ATH
ENTER CMD MODE: +++
EXIT CMD MODE.: ATO
QUERY MOST COMMANDS FOLLOWED BY '?'""")
DOT_SECONDS = 0.5             # joining a Wi-Fi: a dot each, 20 before giving up
# Ultimate 64 / Ultimate-II (github.com/GideonZ/1541ultimate, modem.cc)
ULTIMATE_REGS = (0, 0, 43, 13, 10, 8, 2, 50, 2, 6, 14, 95, 50, 0, 0, 0)
ULTIMATE_ID = "ULTIMATE-II MODEM EMULATION LAYER\rMADE BY GIDEON\rVERSION V1.1\r"
# Zimodem (github.com/bozimmerman/Zimodem): the S-registers after ATZ; 46-57
# are the ESP8266's pins and their polarity
ZIMODEM_REGS = {0: 1, 2: 43, 3: 13, 4: 10, 5: 8, 40: 127, 41: 0, 42: -1, 43: -1, 44: 0, 45: 0,
                46: 0, 47: 2, 48: 0, 49: 5, 50: 0, 51: 4, 52: 0, 53: 14, 54: 0, 55: 12, 56: 0,
                57: 13, 60: 0, 61: 5, 62: 1, 63: 0}
ZIMODEM_SAVED_REGS = (0, *range(46, 58), 41, 60, 62, 63)   # what AT&W keeps
# numeric CONNECT: the first speed above the line's one decides
ZIMODEM_CONNECT = ((1200, 1), (2400, 5), (4800, 10), (7200, 11), (9600, 24),
                   (12000, 12), (14400, 25), (19200, 13))
ESCAPE_SECONDS = 0.9          # Zimodem: silence before and after +++
RING_SECONDS = 6.0
RINGS = 4                     # then the caller gets the busy message
SWITCH_SECONDS = 5.0          # AT$SB: between the message and the new speed
DIAL_MODIFIERS = ",EXPRTS+"   # Zimodem's ATD modifiers
PROXY_HEADER_LIMIT = 16384

# Telnet protocol bytes
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
OPT_ECHO, OPT_SGA, OPT_TTYPE = 1, 3, 24


def create_default_files():
    if not os.path.exists(WIFI_LIST_FILE):
        with open(WIFI_LIST_FILE, "w") as f:
            f.write("HOME,-55,*\nBBS1,-62,*\nPUBLIC,-80,\n")


def get_local_ip():
    """The machine's active local IP address."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "0.0.0.0"
    finally:
        s.close()


def atoi(text):
    """C's atoi: the number the text starts with, else 0."""
    m = re.match(r"\s*[+-]?\d+", text)
    return int(m.group()) if m else 0


def crc8(data):
    crc = 0
    for b in data:
        for _ in range(8):
            mix = (crc ^ b) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            b >>= 1
    return crc


def get_mac_address():
    """A stable fake ESP-style MAC address derived from the host name."""
    h = hashlib.md5(socket.gethostname().encode()).hexdigest()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper()


def ascii_to_petscii(data):
    out = bytearray()
    for b in data:
        if 65 <= b <= 90:      # ASCII upper -> PETSCII shifted
            out.append(b + 128)
        elif 97 <= b <= 122:   # ASCII lower -> PETSCII unshifted
            out.append(b - 32)
        else:
            out.append(b)
    return bytes(out)


def petscii_to_ascii_byte(b):
    if 193 <= b <= 218:        # PETSCII shifted -> ASCII lowercase
        return b - 128 + 32
    if 65 <= b <= 90:          # PETSCII unshifted -> ASCII uppercase
        return b
    return b


# Firmware-inspired defaults, not cycle-accurate hardware models.
PROFILES = {
    "generic": (8192, 8192, 1200, "drain", 14, "crlf"),
    "zimodem": (4095, 4096, 1200, "drain", None, "crlf"),
    "ultimate64": (512, 2048, 38400, "eof", None, "cr"),
    "sixfour": (8192, 8192, 300, "drain", None, "crlf"),
}


class Throttle:
    """A queue of output for the retro machine, paced at about baud/10 bytes
    per second in small batches. pump() sends what is due without waiting,
    so the modem can hold the rest (XOFF) and keep serving its input."""

    def __init__(self, baud):
        self.cps = baud / 10.0 if baud > 0 else 0.0
        self.batch = max(1, int(self.cps * 0.05)) if self.cps else 4096
        self.next_free = time.monotonic()
        self.queue = bytearray()
        self.wire = bytearray()  # partially written encoded batch
        self.controls = []  # (payload bytes before event, raw IP232 bytes)

        # One flag per queued byte distinguishes call data from local replies.
        self.payload = bytearray()
        self.wire_payload = False
        self.half_escape = False
        self.last_progress = None

    def set_baud(self, baud):
        self.cps = baud / 10.0
        self.batch = max(1, int(self.cps * 0.05))

    def discard_payload(self):
        """Keep local replies, DCD transitions and the tail of a started FF pair."""
        dropped = sum(self.payload)
        self.controls = [(pos - self.payload.count(1, 0, pos), event)
                         for pos, event in self.controls]
        self.queue[:] = bytes(b for i, b in enumerate(self.queue)
                              if i >= len(self.payload) or not self.payload[i])
        self.payload = bytearray(len(self.queue))
        if self.wire_payload:
            del self.wire[int(self.half_escape):]
            self.wire_payload = False
            self.half_escape = False
            self.next_free = 0
        return dropped

    def pump(self, sock, encode=bytes, debug=None):
        while self.queue or self.controls or self.wire:
            if self.wire:
                try:
                    if hasattr(sock, "send"):
                        n = sock.send(self.wire)
                        if not n:
                            raise OSError("serial socket closed")
                        if self.wire_payload:
                            self.last_progress = time.monotonic()
                            if encode is IP232.encode:
                                self.half_escape ^= bool(self.wire.count(255, 0, n) % 2)
                        del self.wire[:n]
                    else:  # simple test sinks
                        sock.sendall(self.wire)
                        if self.wire_payload:
                            self.last_progress = time.monotonic()
                        self.wire.clear()
                except BlockingIOError:
                    return
                continue
            if self.controls and self.controls[0][0] == 0:
                _, wire = self.controls.pop(0)
                self.wire_payload = False
                self.wire.extend(wire)
                if debug:
                    debug("IP232 CONTROL TX", wire)
                continue
            now = time.monotonic()
            if self.cps and self.next_free > now:
                return
            limit = min(self.batch, self.controls[0][0]) if self.controls else self.batch
            self.wire_payload = bool(self.payload and self.payload[0])
            self.half_escape = False
            boundary = self.payload.find(bytes([int(not self.wire_payload)]), 0, limit)
            if boundary > 0:
                limit = boundary
            part = bytes(self.queue[:limit])
            del self.payload[:len(part)]
            del self.queue[:len(part)]
            self.controls = [(offset - len(part), wire) for offset, wire in self.controls]
            wire = encode(part)
            self.wire.extend(wire)
            if debug:
                debug(f"SERIAL TX pending={len(self.queue)}", wire)
            if self.cps:
                self.next_free = max(self.next_free, now) + len(part) / self.cps

    def wait(self):
        """Seconds until the next batch is due (None: nothing queued)."""
        if self.wire or (self.controls and self.controls[0][0] == 0):
            return 0.0
        if not self.queue:
            return None
        return max(0.0, self.next_free - time.monotonic()) if self.cps else 0.0


class IP232:
    """One decoder per serial TCP session; control events retain wire order."""
    def __init__(self):
        self.escaped = False

    @staticmethod
    def encode(data):
        return data.replace(b"\xff", b"\xff\xff")

    def feed(self, data):
        pending = bytearray()
        for b in data:
            if self.escaped:
                self.escaped = False
                if b == 255:
                    pending.append(b)
                elif b in (0, 1):
                    if pending:
                        yield bytes(pending)
                        pending.clear()
                    yield bool(b)
                # Unknown escape sequences are ignored.
            elif b == 255:
                self.escaped = True
            else:
                pending.append(b)
        if pending:
            yield bytes(pending)


class TelnetFilter:
    """Filter Telnet control traffic while preserving the remote data stream."""

    def __init__(self):
        self.state = 0
        self.verb = 0
        self.answered = set()

    def feed(self, data):
        out, reply = bytearray(), bytearray()
        for b in data:
            if self.state == 0:
                if b == IAC:
                    self.state = 1
                else:
                    out.append(b)
            elif self.state == 1:
                if b == IAC:
                    out.append(IAC)
                    self.state = 0
                elif b in (DO, DONT, WILL, WONT):
                    self.verb = b
                    self.state = 2
                elif b == SB:
                    self.state = 3
                else:
                    self.state = 0
            elif self.state == 2:
                self.state = 0
                if (self.verb, b) in self.answered:
                    continue
                self.answered.add((self.verb, b))
                if self.verb == DO:
                    reply += bytes([IAC, WILL if b == OPT_SGA else WONT, b])
                elif self.verb == WILL:
                    reply += bytes([IAC, DO if b in (OPT_ECHO, OPT_SGA) else DONT, b])
            elif self.state == 3:
                if b == IAC:
                    self.state = 4
            elif self.state == 4:
                self.state = 0 if b == SE else 3
        return bytes(out), bytes(reply)


class ZimodemTelnet(TelnetFilter):
    """Zimodem's handleAsciiIAC: refuses everything but the terminal type."""

    def feed(self, data):
        out, reply = bytearray(), bytearray()
        for b in data:
            if self.state == 0:
                if b == IAC:
                    self.state = 1
                else:
                    out.append(b)
            elif self.state == 1:
                self.state = 0
                if b == IAC:
                    out.append(IAC)
                elif b in (DO, DONT, WILL, WONT):
                    self.verb, self.state = b, 2
                elif b == SB:
                    self.state = 3
            elif self.state == 2:
                self.state = 0
                if self.verb in (DO, DONT):
                    reply += bytes([IAC, WILL if self.verb == DO and b == OPT_TTYPE else WONT, b])
                elif self.verb == WILL:
                    reply += bytes([IAC, DO if b == OPT_TTYPE else DONT, b])
            elif self.state == 3:
                self.verb, self.state = b, 4
            elif self.state == 4:
                if b == IAC:
                    self.state = 5
            elif b == SE:
                self.state = 0
                if self.verb == OPT_TTYPE:
                    reply += bytes([IAC, SB, OPT_TTYPE, 0]) + b"Zimodem" + bytes([IAC, SE])
            elif b != IAC:
                self.state = 4
        return bytes(out), bytes(reply)


class SixFourTelnet(TelnetFilter):
    """SIXFOUR with ATNET1: any command is two bytes; no to every DO, yes to
    every WILL. A subnegotiation isn't known: its content passes."""

    def feed(self, data):
        out, reply = bytearray(), bytearray()
        for b in data:
            if self.state == 0:
                if b == IAC:
                    self.state = 1
                else:
                    out.append(b)
            elif self.state == 1:
                if b == IAC:
                    out.append(IAC)
                    self.state = 0
                else:
                    self.verb, self.state = b, 2
            else:
                self.state = 0
                if self.verb in (DO, WILL):
                    reply += bytes([IAC, WONT if self.verb == DO else DO, b])
        return bytes(out), bytes(reply)


class WiFiModem:
    def __init__(self, args):
        self.ip232_enabled = getattr(args, "ip232", True)
        self.ip232 = IP232()
        self.dtr = False
        self.dcd = None
        self.profile_selected = getattr(args, "profile", None) is not None
        self.profile = getattr(args, "profile", None) or "generic"
        rx, tx, baud, loss, s10, eol = PROFILES[self.profile]

        def option(name, default):
            value = getattr(args, name, None)
            return default if value is None else value

        self.baud = option("s", baud)
        self.rx_buffer = option("rx_buffer", rx)
        self.tx_buffer = option("tx_buffer", tx)
        self.carrier_loss = option("carrier_loss", loss)
        self.default_s10 = option("s10", s10)
        self.default_eol = option("eol", eol)
        self.drain_timeout = option("drain_timeout", None)
        self.drain_idle_timeout = option("drain_idle_timeout", None)
        self.rx_paused = False
        self.remote_tx = bytearray()
        self.proxy_tx = bytearray()
        self.eof_at = None
        self.tx_failed = False
        self.connect_timeout = args.timeout
        self.proxy = getattr(args, "proxy", None)
        self.proxy_target = None
        self.proxy_buffer = bytearray()
        self.proxy_request_sent = False
        self.telnet_mode = args.telnet
        # Zimodem's S modifier: TLS, and like the card (setInsecure) no
        # check of the certificate unless --verify-tls asks for it
        self.tls = ssl.create_default_context()
        if not getattr(args, "verify_tls", False):
            self.tls.check_hostname = False
            self.tls.verify_mode = ssl.CERT_NONE
        self.trace = open(args.trace, "ab") if args.trace else None
        self.debug_io = getattr(args, "debug_io", False)
        self.log = getattr(args, "log", False) or self.debug_io
        self.log_t0 = time.monotonic()
        self.log_in = bytearray()     # machine -> modem, command mode
        self.log_out = bytearray()    # modem -> machine, the modem's own replies
        self.log_in_t = self.log_out_t = 0.0
        # SIXFOUR: incoming calls and the speed of the serial port
        self.listen_port = option("listen", SIXFOUR_PORT if self.profile == "sixfour" else 0)
        self.listen_bind = option("listen_bind", "127.0.0.1")
        self.listener = None
        self.caller = None            # rings, not answered yet
        self.caller_ip = ""
        self.rings = 0
        self.next_ring = 0.0
        self.answer_at = None         # auto-answer: CONNECT is due
        self.auto_answer = True
        self.busy_message = SIXFOUR_BUSY
        self.call_t0 = self.log_t0    # the firmware counts from its start, too
        self.card_baud = self.baud or 9600   # -s 0: no pacing, but a speed to show
        self.switch_to = None         # AT$SB: (new speed, when)
        # A TCP line has no speed: "garbage" or "silent" stands in for a card
        # at another speed than the machine, until AT$SB sets one
        self.wrong_speed = getattr(args, "wrong_speed", None)

        # A card powered on with the emulator: the SIXFOUR waits for a RETURN
        # (one at another speed has had its own), Zimodem prints its banner
        self.booted = self.profile != "sixfour" or bool(self.wrong_speed)
        self.banner_due = self.profile in ("generic", "zimodem")
        self.after_space = None       # SIXFOUR: PRESS SPACE, then call this
        self.dcd_always = option("dcd", "always" if self.profile == "ultimate64" else "call") == "always"

        self.throttle = Throttle(self.baud)
        self.read_size = self.throttle.batch * 2 if self.throttle.cps else 4096

        self.phonebook = {}
        self.load_phonebook(args.n or [])

        # Wi-Fi state survives client reconnects, like a powered-on card.
        self.wifi_connected = bool(args.ssid) and self.booted
        self.current_ssid = args.ssid or ""
        self.ssid = args.ssid or ""                   # as set in the card
        self.password = "PASSWORD" if args.ssid else ""
        if self.profile == "sixfour":
            self.sixfour_factory()
            self.ssid = args.ssid or ""
            self.password = "PASSWORD" if args.ssid else ""
            for slot in range(10):
                target = self.phonebook.get(str(slot)) or self.phonebook.get(f"S{slot}")
                if target:
                    self.dials[slot] = target
            self.hex_echo = False
            self.sixfour_save()
        # Zimodem: what AT&W saved, the connection's number, ATP's extras
        self.saved = {}
        self.saved_wifi = (self.ssid, self.password)
        self.connection = 0
        self.endpoint = ""
        self.remote_petscii = False
        self.phone_extras = {}                        # number: (modifiers, notes)
        # Ultimate: the state of "A", "T", and a number dialled during a call
        self.at_state = 0
        self.next_dial = None

        self.client = None
        self.remote = None
        self.carrier_loss_deadline = None
        self.remote_flow = FCT_DISABLED
        self.telnet = None
        self.data_mode = False
        self.cmdbuf = bytearray()
        self.last_cmd = ""

        # Escape sequence & S-Register tracking
        self.s_registers = {
            0: 0,           # S0: auto answer ring count (0 = disabled)
            1: 0,           # S1: ring counter
            2: ord('+'),    # S2: escape character (default '+')
            10: 14,         # S10: carrier loss delay (100 ms units)
            12: 50          # S12: escape guard time in jiffies (50 * 20ms = 1 second)
        }
        self.last_accessed_register = 0
        self.plus_count = 0
        self.last_rx = 0.0
        self.reset_settings()

    # ---------- setup ----------

    def reset_settings(self):
        if self.default_s10 is None:
            self.s_registers.pop(10, None)
        else:
            self.s_registers[10] = self.default_s10
        self.dtr_mode = {"zimodem": 0, "sixfour": 0}.get(self.profile, 2)
        self.dcd_mode = 0 if self.dcd_always else 1
        self.echo = True
        self.verbose = True
        self.quiet = False
        self.line_end = b"\r" if self.default_eol == "cr" else b"\r\n"
        self.petscii = False
        self.flow = FCT_DISABLED
        self.xon = True
        self.long_results = True
        self.busy_mode = False
        if self.profile == "zimodem":
            self.s_registers = dict(ZIMODEM_REGS)
            if self.default_s10 is not None:
                self.s_registers[10] = self.default_s10
        elif self.profile == "ultimate64":
            self.s_registers = dict(enumerate(ULTIMATE_REGS))
            if self.default_s10 is not None:
                self.s_registers[10] = self.default_s10

    def load_phonebook(self, entries):
        files = [e[1:] if e.startswith("@") else e for e in entries if "=" not in e]
        for path in files:
            if not os.path.exists(path):
                print(f"[-] Phonebook {path} not found")
                continue
            with open(path) as f:
                for line in f:
                    self.add_phonebook_entry(line)
        for e in entries:
            if "=" in e:
                self.add_phonebook_entry(e)
        if entries:
            print(f"[*] Loaded {len(self.phonebook)} phonebook entries")

    def add_phonebook_entry(self, line):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            num, target = line.split("=", 1)
            self.phonebook[num.strip()] = target.strip()

    def ip(self):
        return get_local_ip() if self.wifi_connected else "0.0.0.0"

    @staticmethod
    def read_wifi_list():
        nets = []
        if os.path.exists(WIFI_LIST_FILE):
            with open(WIFI_LIST_FILE) as f:
                for line in f:
                    parts = [p.strip() for p in line.strip().split(",")]
                    if len(parts) >= 2 and parts[0]:
                        nets.append((parts[0], parts[1], parts[2] if len(parts) > 2 else ""))
        return nets

    def zimodem_banner(self):
        if not self.ssid:
            status = "INITIALIZED"
        elif self.wifi_connected:
            status = f"CONNECTED TO {self.ssid} ({self.ip()})"
        else:
            status = f"ERROR ON {self.ssid}"
        return [*ZIMODEM_BANNER, status, "READY."]

    def session_banner(self):
        """What the machine hears when it connects. The real cards print only
        when they are switched on, so only once; the SIXFOUR waits for RETURN,
        the Ultimate says nothing."""
        if not self.banner_due:
            return []
        if self.profile == "zimodem":
            self.banner_due = False
            return self.zimodem_banner()
        wifi = self.current_ssid if self.wifi_connected else "NOT CONNECTED"
        return [f"{VERSION} ({self.profile})",
                f"BAUD: {self.baud} | WIFI: {wifi} | IP: {self.ip()}",
                "READY"]

    # ---------- output to the retro machine ----------

    def held(self):
        """XOFF came: output waits for XON (Zimodem's isSerialOut)."""
        return self.flow == FCT_NORMAL and not self.xon

    # ---------- --log ----------

    def debug(self, event, data=None):
        if self.debug_io:
            suffix = "" if data is None else f" {len(data)} bytes {data!r}"
            print(f"{time.monotonic() - self.log_t0:9.3f} IO {event}{suffix}", flush=True)

    def log_event(self, text):
        if self.log:
            self.log_flush(force=True)
            print(f"{time.monotonic() - self.log_t0:9.3f} ---- {text}", flush=True)

    def log_bytes(self, way, data):
        """Collect bytes for the log: printed a line at a time (see log_flush)."""
        if not self.log or not data:
            return
        buf = self.log_in if way == "in" else self.log_out
        if not buf:
            now = time.monotonic()
            if way == "in":
                self.log_in_t = now
            else:
                self.log_out_t = now
        buf += data

    def log_flush(self, force=False):
        """Print what was collected once it holds a line end, or after half a
        second (typing, an echo without CR)."""
        if not self.log:
            return
        now = time.monotonic()
        for tag, buf, t in (("MC> ", self.log_in, self.log_in_t),
                            ("<MOD", self.log_out, self.log_out_t)):
            if buf and (force or b"\r" in buf or b"\n" in buf or now - t >= 0.5):
                text = repr(bytes(buf))[2:-1]
                print(f"{t - self.log_t0:9.3f} {tag} {text}", flush=True)
                buf.clear()

    def reply(self, data):
        """The modem's own output (echo, results, messages)."""
        self.log_bytes("out", data)
        self.out(data)

    def out(self, data, payload=False):
        """Everything for the retro machine goes through the paced queue."""
        if self.wrong_speed == "silent":
            return
        if self.wrong_speed == "garbage":
            data = self.garble(data)
        self.throttle.payload.extend(bytes([payload]) * len(data))
        self.throttle.queue += data
        self.flush()

    @staticmethod
    def garble(data):
        """What a machine at another speed makes of it: never printable."""
        return bytes((b * 37 ^ 0x5A) & 0x7F | 0x80 for b in data)

    def flush(self):
        if self.client and not self.held():
            self.throttle.pump(self.client, IP232.encode if self.ip232_enabled else bytes,
                               self.debug if self.debug_io else None)

    def update_dcd(self):
        active = self.dcd_mode == 0 or self.remote is not None
        if self.ip232_enabled and self.client and active != self.dcd:
            self.throttle.controls.append((len(self.throttle.queue), bytes((255, int(active)))))
            self.debug(f"IP232 DCD QUEUED {self.dcd} -> {active} pending={len(self.throttle.queue)}", bytes((255, int(active))))
            self.dcd = active
            self.log_event(f"IP232 DCD queued {'ON' if active else 'OFF'}")
            self.flush()

    def set_dtr(self, active):
        previous, self.dtr = self.dtr, active
        self.log_event(f"IP232 DTR {'ON' if active else 'OFF'}")
        if self.profile == "ultimate64" and not active:
            self.cmdbuf.clear()               # a partial command is forgotten
            self.at_state = 0
        if self.profile == "zimodem":         # S63=2, and only during a call
            self.dtr_mode = 2 if self.s_registers[63] == 2 and self.data_mode else 0
        if previous and not active:
            if self.dtr_mode == 1 and self.data_mode:
                self.data_mode = False
                self.plus_count = 0
                self.result("OK")
            elif self.dtr_mode in (2, 3):
                had_call = self.remote is not None
                self.hang_up(explicit=True, reason="DTR")
                if self.dtr_mode == 3:
                    self.reset_settings()
                    self.update_dcd()
                if had_call:
                    self.result("NO CARRIER")

    def flow_byte(self, b):
        """XON/XOFF from the machine: True if the modem took the byte."""
        if self.flow != FCT_NORMAL or b not in (XON, XOFF):
            return False
        self.xon = b == XON
        self.debug(f"FLOW {'XON' if self.xon else 'XOFF'} pending={len(self.throttle.queue)}")
        self.flush()
        return True

    def send_raw(self, data):
        if self.petscii:
            data = ascii_to_petscii(data)
        self.reply(data)

    def send_info(self, lines):
        le = self.line_end
        text = le.join(l.encode("ascii", "replace") for l in lines)
        self.send_raw(le + text + le)

    def result(self, name):
        self.debug(f"MODEM RESULT {name} quiet={self.quiet} pending={len(self.throttle.queue)}")
        if self.quiet:
            return
        if self.profile == "sixfour":
            text = name if self.verbose else str(RESULT_CODES[name])
            if self.verbose and name == "CONNECT":
                text = f"CONNECT {self.card_baud}"
            elif self.verbose and name == "NO CARRIER":
                text = f"NO CARRIER ({self.call_length()})"
            if name == "NO CARRIER":
                self.call_t0 = self.log_t0
            self.reply(f"\r\n{text}\r\n".encode())
        elif self.profile == "ultimate64":
            self.reply(self.ultimate_text(name))
        elif self.profile == "zimodem":
            if name == "CONNECT":
                self.zimodem_connect_notice()
            else:
                self.zprint(name if self.verbose else str(RESULT_CODES[name]))
        elif self.verbose:
            self.send_raw(self.line_end + name.encode() + self.line_end)
        else:
            self.send_raw(f"{RESULT_CODES.get(name, 4)}\r".encode())

    # ---------- SIXFOUR: incoming calls ----------

    def call_length(self):
        secs = int(time.monotonic() - self.call_t0)
        return f"{secs // 3600:02}:{secs // 60 % 60:02}:{secs % 60:02}"

    def update_listener(self):
        """The card listens while it is on the Wi-Fi."""
        wanted = bool(self.listen_port) and self.wifi_connected
        if wanted and self.listener is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if os.name != "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((self.listen_bind, self.listen_port))
                sock.listen(4)
                sock.setblocking(False)
            except OSError as e:
                sock.close()
                print(f"[-] No incoming calls: cannot listen on {self.listen_bind}:{self.listen_port} -> {e}")
                self.listen_port = 0
                return
            self.listener = sock
            print(f"[*] Waiting for calls on {self.listen_bind}:{self.listen_port}")
        elif not wanted and self.listener is not None:
            self.close_listener()

    def close_listener(self):
        if self.listener is not None:
            self.listener.close()
            self.listener = None
        self.drop_caller()

    def drop_caller(self, message=False):
        caller, self.caller = self.caller, None
        self.rings = 0
        self.answer_at = None
        if caller is not None:
            self.close_call(caller, message)

    def close_call(self, sock, message):
        try:
            if message:
                # (without a call the card counts from its start)
                sock.settimeout(1.0)
                sock.sendall(f"{self.busy_message}\r\nCURRENT CALL LENGTH: {self.call_length()}\r\n\r\n"
                             .encode("latin-1", "replace"))
        except OSError:
            pass
        finally:
            sock.close()

    def check_calls(self, now):
        """A caller rings, is answered, or hears that the line is busy."""
        self.update_listener()
        if self.listener is None or self.after_space:
            return
        if self.caller is None:
            try:
                sock, addr = self.listener.accept()
            except OSError:
                return
            if self.remote is not None:
                print(f"[-] Call from {addr}: busy")
                self.close_call(sock, True)
                return
            print(f"[+] Call from {addr}")
            self.log_event(f"incoming call from {addr[0]}")
            self.caller, self.caller_ip = sock, addr[0]
            self.rings, self.next_ring = 0, now
        if self.remote is not None:       # dialled out while it rang
            self.drop_caller(message=True)
        elif self.answer_at is not None:
            if now >= self.answer_at:
                self.answer()
        elif self.auto_answer:
            self.send_info([f"RING {self.caller_ip}"])
            self.answer_at = now + 1.0
        elif self.rings >= RINGS:
            print("[-] Call not answered")
            self.drop_caller(message=True)
        elif now >= self.next_ring:
            self.rings += 1
            self.next_ring = now + RING_SECONDS
            self.result("RING")

    def answer(self):
        self.remote, self.caller = self.caller, None
        self.rings = 0
        self.answer_at = None
        self.remote.setblocking(False)
        self.remote.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.telnet = SixFourTelnet() if self.net else None
        self.remote_flow = self.flow
        self.call_t0 = time.monotonic()
        self.log_event(f"call from {self.caller_ip} answered, data mode")
        self.to_stream()
        self.update_dcd()
        self.result("CONNECT")

    # ---------- SIXFOUR: the serial speed ----------

    def set_baud(self, value):
        value = atoi(value)
        if value not in SIXFOUR_BAUDS:
            self.result("ERROR")
        elif value == self.card_baud and not self.wrong_speed:
            self.result("OK")
        else:
            self.reply(f"SWITCHING SERIAL PORT TO {value} IN {SWITCH_SECONDS:.0f} SECONDS\r\n".encode())
            self.switch_to = (value, time.monotonic() + SWITCH_SECONDS)

    def check_switch(self, now):
        if self.switch_to is None or now < self.switch_to[1]:
            return
        speed, self.switch_to, self.wrong_speed = self.switch_to[0], None, None
        self.set_speed(speed)
        self.result("OK")

    def set_speed(self, speed):
        self.card_baud = speed
        if self.baud:                     # -s 0 stays without pacing
            self.baud = speed
            self.throttle.set_baud(speed)
            self.read_size = self.throttle.batch * 2
        self.log_event(f"serial port at {speed}")

    def wrong_speed_byte(self, b):
        """The machine talks at another speed: the card makes nothing of it,
        but here AT$SB gets through (the machine's change to the card's speed,
        which makes it possible, can't be seen on a TCP line)."""
        self.out(bytes([b]))              # garbage, or nothing
        if b != 13:
            self.cmdbuf.append(b)
            return
        line = bytes(self.cmdbuf).decode("ascii", "ignore").strip().upper()
        self.cmdbuf.clear()
        if line.startswith("AT$SB="):
            self.set_baud(line[6:].strip())

    # ---------- command mode ----------

    def command_byte(self, raw):
        if self.switch_to is not None:
            return                        # the card is busy switching
        if self.wrong_speed:
            self.wrong_speed_byte(raw)
            return
        if self.profile in ("sixfour", "zimodem", "ultimate64"):
            {"sixfour": self.sixfour_byte, "zimodem": self.zimodem_byte,
             "ultimate64": self.ultimate_byte}[self.profile](raw)
            return
        if self.flow_byte(raw):
            return
        b = petscii_to_ascii_byte(raw) if self.petscii else raw
        if b in (8, 127) or (self.petscii and raw == 20):  # BS, DEL, C64 INST/DEL
            if self.cmdbuf:
                self.cmdbuf.pop()
                if self.echo:
                    self.reply(bytes([raw]) if self.petscii else b"\x08 \x08")
            return
        if b == 13:
            if self.echo:
                self.reply(bytes([raw]))
            raw_line = bytes(self.cmdbuf)
            line = raw_line.decode("ascii", "ignore").strip()
            self.cmdbuf.clear()
            if line:
                self.execute(line, raw_line)
            return
        if b < 32 or b > 126:
            return
        if self.echo:
            self.reply(bytes([raw]))
        self.cmdbuf.append(b)
        if bytes(self.cmdbuf).upper() == b"A/":
            self.cmdbuf.clear()
            if self.echo:
                self.reply(b"\r")
            if self.last_cmd:
                self.execute(self.last_cmd, self.last_cmd.encode("ascii", "ignore"))
            else:
                self.result("ERROR")

    # ---------- WiFi SIXFOUR, build 20160621182048 ----------

    def say(self, *lines):
        for line in lines:
            self.reply(line.encode("latin-1", "replace") + b"\r\n")

    def sixfour_factory(self):
        self.ssid = self.password = ""
        self.busy_message = SIXFOUR_BUSY
        self.echo = self.verbose = self.auto_answer = True
        self.net = self.telnet_mode == "on"
        self.petscii = False              # ATPET: only bit 7 goes
        self.flow_setting = 0
        self.pin_polarity = 1
        self.server_port = self.listen_port or SIXFOUR_PORT
        self.dials = list(SIXFOUR_DIALS)

    SIXFOUR_SETTINGS = ("ssid", "password", "busy_message", "echo", "verbose", "auto_answer", "net",
                        "petscii", "flow_setting", "pin_polarity", "server_port")

    def sixfour_settings(self):
        """AT&W saves these, and the speed."""
        return {**{n: getattr(self, n) for n in self.SIXFOUR_SETTINGS},
                "dials": list(self.dials), "baud": self.card_baud}

    def sixfour_save(self):
        self.nvram = self.sixfour_settings()

    def sixfour_load(self):
        """ATZ: the saved settings, but not the speed"""
        for name in self.SIXFOUR_SETTINGS:
            setattr(self, name, self.nvram[name])
        self.dials = list(self.nvram["dials"])

    def sixfour_profile(self, p):
        self.say(f"BAUD: {p['baud']}", f"SSID: {p['ssid']}", f"PASS: {p['password']}",
                 f"BUSY MSG: {p['busy_message']}",
                 f"E{p['echo']:d} V{p['verbose']:d} &K{p['flow_setting']} &P{p['pin_polarity']} "
                 f"NET{p['net']:d} PET{p['petscii']:d} S0:{p['auto_answer']:d} ")

    def sixfour_welcome(self):
        self.say("", f"WIFI SIXFOUR BUILD {SIXFOUR_BUILD} BY @PAULRICKARDS",
                 "BASED ON GITHUB.COM/JSALIN/ESP8266_MODEM")

    def sixfour_join(self):
        """connectWiFi(): open networks can't be joined, a password must be set"""
        if not self.ssid or not self.password:
            self.say("CONFIGURE SSID AND PASSWORD. TYPE AT? FOR HELP.")
            return
        self.reply(f"\nCONNECTING TO SSID {self.ssid}".encode("latin-1", "replace"))
        known = self.knows_network(self.ssid)
        if not (self.wifi_connected and self.current_ssid == self.ssid):
            self.hang_up()
            self.wifi_connected = False
            for _ in range(2 if known else 20):
                time.sleep(DOT_SECONDS)
                self.reply(b".")
        self.say("")
        self.wifi_connected = known
        if known:
            self.current_ssid = self.ssid
            self.say(f"CONNECTED TO {self.ssid}", f"IP ADDRESS: {self.ip()}")
        else:
            self.current_ssid = ""
            self.say(f"COULD NOT CONNET TO {self.ssid}")     # (sic)

    def knows_network(self, ssid):
        names = [n[0] for n in self.read_wifi_list()]
        return ssid in names or not names

    def wait_for_space(self, then):
        self.reply(b"PRESS SPACE")
        self.after_space = then

    def sixfour_byte(self, raw):
        if not self.booted:                   # switched on: waits for RETURN
            if raw in (10, 13):
                self.booted = True
                self.sixfour_welcome()
                self.sixfour_join()
                self.result("OK")
            return
        if self.petscii:
            raw &= 127
        if self.after_space:
            if raw == 32:
                then, self.after_space = self.after_space, None
                self.reply(b"\r")
                then()
            return
        if raw in (10, 13):
            line = bytes(self.cmdbuf).strip()
            self.cmdbuf.clear()
            if line:
                self.execute_sixfour(line.decode("latin-1"))
            return
        if raw in (8, 20, 127):
            del self.cmdbuf[-1:]
        elif len(self.cmdbuf) < 256:
            self.cmdbuf.append(raw)
        if self.echo:
            self.reply(bytes([raw]))
        if self.hex_echo and raw not in (8, 20, 127):
            self.reply(b"%X" % raw)

    def execute_sixfour(self, line):
        print(f"[CMD] {line}")
        upper = line.encode("latin-1").upper().decode("latin-1")
        self.reply(b"\r\n")
        ok = "OK"
        switches = {"ATNET0": ("net", False), "ATNET1": ("net", True),
                    "ATS0=0": ("auto_answer", False), "ATS0=1": ("auto_answer", True),
                    "ATPET=0": ("petscii", False), "ATPET=1": ("petscii", True),
                    "ATHEX=0": ("hex_echo", False), "ATHEX=1": ("hex_echo", True)}
        shown = {"ATS0?": lambda: str(int(self.auto_answer)), "ATPET?": lambda: str(int(self.petscii)),
                 "AT$SSID?": lambda: self.ssid, "AT$PASS?": lambda: self.password,
                 "AT$SP?": lambda: str(self.server_port)}
        digits = {"ATE": ("echo", 2), "ATV": ("verbose", 2), "AT&P": ("pin_polarity", 2),
                  "AT&K": ("flow_setting", 3)}       # 2, XON/XOFF, does nothing
        texts = {"AT$BM=": "busy_message", "AT$SSID=": "ssid", "AT$PASS=": "password"}

        if upper == "AT":
            pass
        elif upper[:4] in ("ATDT", "ATDP", "ATDI", "ATDS"):
            self.sixfour_dial(line, upper)
            return
        elif upper in switches:
            setattr(self, *switches[upper])
        elif upper == "ATNET?":
            self.say(str(int(self.net)))
        elif upper == "ATA" and self.caller is not None:
            self.answer()
            return
        elif upper in ("AT?", "ATHELP"):
            self.sixfour_welcome()
            self.say(*SIXFOUR_HELP[0].split("\n"))
            self.wait_for_space(lambda: (self.say(*SIXFOUR_HELP[1].split("\n")), self.result("OK")))
            return
        elif upper == "ATZ":
            self.sixfour_load()
        elif upper == "ATC0":
            self.hang_up()
            self.wifi_connected = False
            self.current_ssid = ""
        elif upper == "ATC1":
            self.sixfour_join()
        elif upper[:3] in digits or upper[:4] in digits:
            key = upper[:3] if upper[:3] in digits else upper[:4]
            name, values = digits[key]
            value = upper[len(key):len(key) + 1]
            if value == "?":
                self.say("", str(int(getattr(self, name))))
            elif value and value in "012"[:values]:
                setattr(self, name, int(value) if values == 3 or name == "pin_polarity" else value == "1")
            else:
                ok = "ERROR"
        elif upper.startswith("AT$SB="):
            self.set_baud(upper[6:])
            return
        elif upper.startswith("AT$SB?"):
            self.say("", str(self.card_baud))            # (no OK)
            return
        elif upper.startswith("AT$BM?"):
            self.say("", self.busy_message)
        elif upper in shown:
            self.say("", shown[upper]())
        elif any(upper.startswith(k) for k in texts):
            key = next(k for k in texts if upper.startswith(k))
            setattr(self, texts[key], line[len(key):])
        elif upper == "ATI":
            self.sixfour_status()
        elif upper == "AT&V":
            self.say("ACTIVE PROFILE:")
            self.sixfour_profile(self.sixfour_settings())
            self.say("SPEED DIAL:", *(f"{i}: {d}" for i, d in enumerate(self.dials)), "")
            self.wait_for_space(self.sixfour_stored)
            return
        elif upper == "AT&W":
            self.sixfour_save()
        elif upper.startswith("AT&Z"):
            slot = atoi(upper[4:5])
            if upper[5:6] == "=":
                self.dials[slot] = line[6:]
            elif upper[5:6] == "?":
                self.say("", self.dials[slot])
            else:
                return                                   # (says nothing at all)
        elif upper == "AT&F":
            speed, self.card_baud = self.card_baud, 300
            self.sixfour_factory()
            self.sixfour_save()
            self.card_baud = speed
        elif upper.startswith("ATH"):                    # in a call or not
            self.hang_up(explicit=True)
            ok = "NO CARRIER"
        elif upper.startswith("AT$RB"):
            self.result("OK")
            self.sixfour_restart()
            return
        elif upper == "ATO":
            if self.remote:
                self.to_stream()
                ok = "CONNECT"
            else:
                ok = "ERROR"
        elif upper.startswith("AT$SP="):
            self.server_port = atoi(upper[6:]) & 0xFFFF
            self.say("", "CHANGES REQUIRES NV SAVE (AT&W) AND RESTART")
        elif upper == "ATIP?":
            self.say(self.ip())
        elif upper.startswith("ATGET"):
            self.sixfour_get(line)
            return
        else:
            ok = "ERROR"
        self.result(ok)

    def sixfour_stored(self):
        self.say("STORED PROFILE:")
        self.sixfour_profile(self.nvram)
        self.say("STORED SPEED DIAL:", *(f"{i}: {d}" for i, d in enumerate(self.nvram["dials"])), "")
        self.result("OK")

    def sixfour_status(self):
        up = self.wifi_connected
        ip = self.ip()
        self.say(f"WIFI STATUS: {'CONNECTED' if up else 'DISCONNECTED'}",
                 f"SSID.......: {self.current_ssid if up else ''}",
                 "MAC ADDRESS: " + ":".join(f"{int(x, 16):X}" for x in get_mac_address().split(":")),
                 f"IP ADDRESS.: {ip}",
                 f"GATEWAY....: {ip.rsplit('.', 1)[0] + '.1' if up else ip}",
                 f"SUBNET MASK: {'255.255.255.0' if up else ip}",
                 f"SERVER PORT: {self.server_port}",
                 f"WEB CONFIG.: HTTP://{ip}")
        if self.remote:
            self.say(f"CALL STATUS: CONNECTED TO {self.peer()}", f"CALL LENGTH: {self.call_length()}")
        else:
            self.say("CALL STATUS: NOT CONNECTED")

    def peer(self):
        try:
            return self.remote.getpeername()[0]
        except OSError:
            return "0.0.0.0"

    def sixfour_restart(self):
        """AT$RB: as if switched off and on"""
        self.hang_up()
        self.drop_caller()
        self.wifi_connected = False
        self.hex_echo = False
        self.sixfour_load()
        if self.nvram["baud"] != self.card_baud:
            self.set_speed(self.nvram["baud"])
        if self.listen_port and self.listen_port != self.server_port:
            self.close_listener()
            self.listen_port = self.server_port
        self.call_t0 = self.log_t0 = time.monotonic()
        self.booted = False

    def sixfour_dial(self, line, upper):
        if self.remote:
            self.result("ERROR")
            return
        if upper[3] == "S":
            # (an empty number has no host; the port's default only shows)
            host, sep, port = self.dials[atoi(upper[4:5])].partition(":")
            host = host if sep else ""
        else:
            host, sep, port = line[4:].partition(":")
        host, port = host.strip(), port.strip() if sep else "23"
        self.say(f"DIALING {host}:{port}")
        number = atoi(port)
        proxied = self.should_proxy(host, number, "", upper[3] == "S")
        telnet = SixFourTelnet if self.net and not proxied else None
        if not self.wifi_connected or not self.connect(host, number, False, FCT_DISABLED, proxied, telnet):
            self.result("NO ANSWER")

    def sixfour_get(self, line):
        """ATGEThttp://host[:port]/path: the request, then a call like any
        other. The firmware counts 12 characters, so https:// finds no host."""
        colon, slash = line.find(":", 12), line.find("/", 12)
        if slash < 0:
            slash = len(line)
        port = 80 if colon < 0 else atoi(line[colon + 1:slash])
        host = line[12:slash if colon < 0 else colon]
        proxied = self.should_proxy(host, port, "")
        telnet = SixFourTelnet if self.net and not proxied else None
        if (self.remote or not self.wifi_connected
                or not self.connect(host, port, False, FCT_DISABLED, proxied, telnet)):
            self.result("NO CARRIER")
            return
        self.to_remote(f"GET {line[slash:] or '/'} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
                       .encode("latin-1", "replace"))

    # ---------- Ultimate 64 / Ultimate-II ----------

    def ultimate_text(self, name):
        return f"\r{name if self.verbose else RESULT_CODES[name]}\r".encode()

    def ultimate_byte(self, raw):
        if self.echo:
            self.reply(bytes([raw]))
        c = raw - 32 if 97 <= raw <= 122 else raw
        if self.at_state < 2:                 # anything before AT is skipped
            if c == 65:
                self.at_state = 1
            else:
                self.at_state = 2 if self.at_state == 1 and c == 84 else 0
                self.cmdbuf.clear()
        elif c in (8, 20):
            del self.cmdbuf[-1:]
        elif c == 13:
            line = bytes(self.cmdbuf).decode("latin-1")
            self.at_state = 0
            self.cmdbuf.clear()
            self.execute_ultimate(line)
        elif len(self.cmdbuf) < 63:
            self.cmdbuf.append(c)

    def execute_ultimate(self, line):
        """One answer for the whole line: the last command's."""
        print(f"[CMD] AT{line}")
        answer, answers, hang_up = self.ultimate_text("OK"), True, False
        i = 0

        def number():
            nonlocal i
            j = i
            while j < len(line) and line[j].isdigit():
                j += 1
            i, n = j, int(line[i:j] or 0)
            return n

        while i < len(line):
            ch = line[i]
            i += 1
            if ch == "D":                     # DT, DP: any second letter
                self.next_dial = line[i + 1:]
                answer = b""
                break
            elif ch == "I":
                answer = ULTIMATE_ID.encode()
            elif ch == "Z":
                self.s_registers = dict(enumerate(ULTIMATE_REGS))
                hang_up = True
            elif ch == "H":
                self.busy_mode = number() > 0
                hang_up = True
            elif ch == "A":
                answers = False
            elif ch == "O":
                if self.remote and not hang_up:
                    self.to_stream()
                    answer = b""
                else:
                    answer = self.ultimate_text("NO CARRIER")
            elif ch in "VEM":
                n = number()
                if ch == "V" and n < 2:
                    self.verbose = bool(n)
                elif ch == "E" and n < 2:
                    self.echo = bool(n)
                answer = self.ultimate_text("ERROR" if n > 1 else "OK")
            elif ch == "S":
                self.last_accessed_register = number()
            elif ch == "?":
                answer = f"{self.s_registers.get(self.last_accessed_register, 0)}\r".encode()
            elif ch == "=":
                value = atoi(line[i:])
                number()
                if self.last_accessed_register < len(ULTIMATE_REGS):
                    self.s_registers[self.last_accessed_register] = value & 255
            else:
                answer = self.ultimate_text("ERROR")
                break
        if answers:
            self.reply(answer)
        if hang_up and self.remote:
            self.hang_up(explicit=True)
            self.result("NO CARRIER")

    def ultimate_dial(self, target):
        target = target.lstrip(" ")
        colon = target.find(":", 2)
        host, port = (target, 80) if colon < 0 else (target[:colon], atoi(target[colon + 1:]))
        try:
            if not self.wifi_connected or not host:
                raise OSError("no network" if host else "no host")
            proxied = self.should_proxy(host, port, "")
            if not proxied:
                socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as e:
            print(f"[-] Cannot resolve dialing {target!r} ({e})")
            self.result("NO ANSWER")
            return
        telnet = TelnetFilter if self.telnet_mode == "on" and not proxied else None
        if not self.connect(host, port, False, FCT_DISABLED, proxied, telnet):
            self.result("NO CARRIER")

    # ---------- Zimodem 4.0.3 ----------

    def zprint(self, text):
        self.send_raw(text.encode("latin-1", "replace") + self.line_end)

    def zimodem_connect_notice(self):
        """CONNECT and the connection's number, or with S41=1 the speed"""
        if self.verbose:
            number = self.card_baud if self.s_registers[41] else self.connection
            self.zprint(f"CONNECT {number}" if self.long_results else "CONNECT")
        elif self.long_results:
            self.zprint(str(next((code for above, code in ZIMODEM_CONNECT if self.card_baud < above), 28)))
        else:
            self.zprint("1")

    def zimodem_byte(self, raw):
        ends = (self.s_registers[3], self.s_registers[4])
        if raw in ends:
            if self.echo:
                self.reply(self.line_end)
            line = bytes(self.cmdbuf)
            self.cmdbuf.clear()
            if line:
                self.execute_zimodem(line)
            return
        if raw == 0:
            return
        self.watch_escape(raw, time.monotonic())
        if self.flow_byte(raw):
            return
        if self.echo:
            self.reply(bytes([raw]))
        back = self.s_registers[5]
        if raw == back or (back == 8 and raw in (20, 127)):
            del self.cmdbuf[-1:]
            return
        self.cmdbuf.append(raw)
        if len(self.cmdbuf) >= 256 or bytes(self.cmdbuf).lower() == b"a/":
            line = bytes(self.cmdbuf[:255])
            self.cmdbuf.clear()
            self.execute_zimodem(line)

    def zimodem_escape(self, now):
        """+++ between two silences in command mode hangs up"""
        if not self.escaped(now):
            return
        line = bytes(self.cmdbuf)
        self.cmdbuf.clear()
        if line == bytes([self.s_registers[2]]) * 3 and self.remote:
            self.hang_up(explicit=True, reason="+++")
            self.zimodem_lost(f" {self.endpoint}")

    def zimodem_lost(self, more=""):
        """A call that ends in command mode says which one it was."""
        if self.verbose and self.long_results and not self.s_registers[41]:
            if not self.quiet:
                self.zprint(f"NO CARRIER {self.connection}{more}")
        else:
            self.result("NO CARRIER")

    def execute_zimodem(self, raw_line):
        if self.petscii:
            raw_line = bytes(petscii_to_ascii_byte(b) for b in raw_line)
        line = raw_line.decode("latin-1").strip()
        if line.lower() == "a/":
            line = self.last_cmd
        print(f"[CMD] {line}")
        at = line.lower().find("at")
        if at < 0:
            return                            # no answer at all
        saved = line
        result = "OK"
        i = at + 2
        while i < len(line):
            # one command: its letter, modifiers, and a value
            while i < len(line) and line[i] in " \t":
                i += 1
            ch = line[i].lower()
            i += 1
            second, mods, value = "", "", ""
            digits_only = True
            if ch in "+$":
                value, i = line[i:], len(line)
            elif ch in "&%":
                second = line[i:i + 1].lower()
                i += 1
            while i < len(line) and line[i] in " \t":
                i += 1
            if i < len(line):
                if line[i] != '"' and ch in "dcpatw":
                    while i < len(line) and line[i].lower() in ",exprts+":
                        mods += line[i].lower()
                        i += 1
                    while i < len(line) and line[i] in " \t":
                        i += 1
                    if line[i:i + 1] == '"':
                        value, i = self.zimodem_quoted(line, i)
                    else:
                        value, i = line[i:], len(line)
                    digits_only = all(c in ("0123456789-@,;" if ch == "d" else "0123456789-") for c in value)
                    if ch == "d" and digits_only and value.endswith(";"):
                        mods += ";"
                elif line[i] == '"':
                    digits_only = False
                    value, i = self.zimodem_quoted(line, i)
                else:
                    start = i
                    while i < len(line) and not (line[i].isascii() and line[i].isalpha()) and line[i] not in "&%+ ":
                        i += 1
                    value = line[start:i]
                    digits_only = all(c in "0123456789-" for c in value)
            n = int("0" + "".join(c for c in value if c in "0123456789")) if digits_only else 0
            answer = self.zimodem_command(ch, second, mods, value, n, digits_only)
            if answer is not None:            # some leave the last one's answer
                result = answer               # (an error doesn't stop the line)
        self.last_cmd = saved
        if result:                            # "" is said already
            self.result(result)

    @staticmethod
    def zimodem_quoted(line, i):
        j = i + 1
        while j < len(line) and (line[j] != '"' or line[j - 1] == "\\"):
            j += 1
        return line[i + 1:j], min(len(line), j + 1)

    def zimodem_command(self, ch, second, mods, value, n, number):
        """None: no change to the line's result, "": nothing more to say"""
        bad = None if number else "ERROR"
        if ch == "z":
            self.zimodem_reset()
            return "OK"
        if ch in "ny":
            return None if ch == "n" else bad or "OK"
        if ch == "m":
            return bad or "OK"
        if ch == "a":                         # ATA<port>, a listener, isn't here
            return "OK" if n == 0 else "ERROR"
        if ch == "e":
            if number:
                self.echo = n > 0
            return bad
        if ch == "f":
            if not number or n > FCT_DISABLED:
                return "ERROR"
            self.set_flow(n)
            return None
        if ch == "x":
            if number:
                self.long_results = n > 0
            return bad
        if ch == "v":
            if number:
                self.verbose = n > 0
            return bad
        if ch == "q":
            if number:
                self.quiet = n > 0
            return bad
        if ch == "r":
            if not number or n > 3:
                return "ERROR"
            cr, lf = bytes([self.s_registers[3]]), bytes([self.s_registers[4]])
            self.line_end = (cr, cr + lf, lf + cr, lf)[n]
            return "OK"
        if ch == "b":
            return self.zimodem_baud(value)
        if ch == "h":
            return self.zimodem_hang_up(value, n, number)
        if ch == "d":
            return self.zimodem_dial(mods, value, n, number)
        if ch == "o":
            if value and n:
                return "ERROR"                # (another connection's number)
            if not self.remote:
                return "ERROR"
            return self.zimodem_resume()
        if ch == "c":
            return self.zimodem_check(mods, value, n, number)
        if ch == "p":
            return self.zimodem_phonebook(mods, value, n, number)
        if ch == "w":
            return self.zimodem_wifi(value, n, number)
        if ch == "i":
            return self.zimodem_info(n)
        if ch == "s":
            return self.zimodem_register(value, n, number)
        if ch == "$":
            return self.zimodem_variable(value)
        if ch == "&":
            return self.zimodem_amp(second, value, n, number)
        return "ERROR"                        # and what isn't here: L, T, +...

    ZIMODEM_SETTINGS = ("echo", "quiet", "verbose", "long_results", "line_end", "flow")

    def zimodem_reset(self):
        self.hang_up(explicit=True, reason="reset")
        self.reset_settings()
        self.s_registers.update(self.saved.get("regs", {}))
        for name in self.ZIMODEM_SETTINGS:
            if name in self.saved:
                setattr(self, name, self.saved[name])
        self.update_dcd()

    def zimodem_baud(self, value):
        m = re.fullmatch(r"(\d+),[5-8][oemnOEMN][12]", value)
        speed = int(m.group(1)) if m else int(value) if value.isascii() and value.isdigit() else 0
        if speed != self.card_baud or not value:
            if not 128 <= speed <= 921600:
                return "ERROR"
            self.set_speed(speed)
        return "OK"

    def zimodem_hang_up(self, value, n, number):
        if not value or (number and n == 0):
            if value and not self.remote and not self.busy_mode:
                return "ERROR"
            self.busy_mode = False
        elif n and self.remote and n == self.connection:
            pass
        elif n == 1:
            self.busy_mode = True
            return "OK"
        else:
            return "ERROR"
        self.hang_up(explicit=True)
        return "OK"

    def zimodem_resume(self):
        """ATO, ATD alone: OK, or CONNECT with S0=0"""
        self.to_stream()
        self.petscii = self.remote_petscii
        if self.s_registers[0] == 0:
            self.result("CONNECT")
            return ""
        return "OK"

    def zimodem_dial(self, mods, value, n, number):
        if not value:
            return self.zimodem_resume() if self.remote else "ERROR"
        from_phonebook = number
        if number:
            address = self.phonebook.get(str(n))
            if address is None:
                return "ERROR"
            # (a phonebook.txt line has no modifiers: those dialled count)
            mods = self.phone_extras.get(str(n), (mods, ""))[0]
            value = address
        if self.remote:
            return "ERROR"                    # here: one connection at a time
        host, sep, port = value.rpartition("@")[2].partition(":")
        port = atoi(port) if sep else 23
        self.connection += 1                  # counted, up or not
        if not self.wifi_connected:
            return "NO ANSWER"
        flow = (FCT_RTSCTS if "r" in mods else FCT_NORMAL if "x" in mods
                else FCT_RTSCTS if self.flow == FCT_RTSCTS else FCT_DISABLED)
        proxied = self.should_proxy(host, port, mods.upper(), from_phonebook)
        telnet = {"on": True, "off": False}.get(self.telnet_mode, "t" in mods and bool(self.s_registers[62]))
        before, self.petscii = self.petscii, "p" in mods
        self.remote_petscii = self.petscii
        if not self.connect(host, port, "s" in mods, flow, proxied,
                            ZimodemTelnet if telnet and not proxied else None):
            self.petscii = before
            return "NO ANSWER"
        self.endpoint = f"{host}:{port}"
        return ""

    def zimodem_check(self, mods, value, n, number):
        if not self.wifi_connected and not self.remote and (not value or (number and n == 0)):
            return "OK" if self.ssid and self.zimodem_join(self.ssid, self.password) else "ERROR"
        if value or mods or not self.remote:  # (packet connections aren't here)
            return "ERROR"
        self.zprint(f"CONNECTED {self.connection} {self.endpoint}")
        return ""

    def zimodem_phonebook(self, mods, value, n, number):
        if number or value == "?":
            for key in sorted((k for k in self.phonebook if k.isdigit()), key=int):
                entry_mods, notes = self.phone_extras.get(key, ("", ""))
                if (value and number and n and int(key) != n) or (mods and sorted(mods) != sorted(entry_mods)):
                    continue
                text = f"{key:<10} {entry_mods}{' ' * max(0, 4 - len(entry_mods))} {self.phonebook[key]}"
                self.zprint(text if number else f"{text} ({notes})")
            return "OK"
        key, sep, rest = value.partition("=")
        if not sep or not key.isascii() or not key.isdigit() or len(key) > 9:
            return "ERROR"
        key = str(int(key))
        if rest in ("DELETE", "delete"):
            self.phone_extras.pop(key, None)
            return "OK" if self.phonebook.pop(key, None) else "ERROR"
        address, _, notes = rest.partition(",")
        if not re.fullmatch(r".+:\d+", address):
            return "ERROR"
        self.phonebook[key] = address
        self.phone_extras[key] = (mods, notes)
        return "OK"

    def zimodem_join(self, ssid, password):
        self.hang_up()
        needs = next((net[2] == "*" for net in self.read_wifi_list() if net[0] == ssid), False)
        self.wifi_connected = self.knows_network(ssid) and bool(password or not needs)
        time.sleep(DOT_SECONDS * (2 if self.wifi_connected else 20))
        self.current_ssid = ssid if self.wifi_connected else ""
        return self.wifi_connected

    def zimodem_wifi(self, value, n, number):
        if number:                            # ATW, ATW0, ATW5: list them
            nets = self.read_wifi_list()
            for ssid, rssi, locked in nets[:n] if 0 < n < len(nets) else nets:
                self.zprint(f"{ssid} ({rssi}){'*' if locked == '*' else ' '}")
            return "OK"
        ssid, _, password = value.partition(",")
        password = re.sub(r"(,\s*[\d. ]+){4}$", "", password)     # static addresses
        if not self.zimodem_join(ssid, password):
            return "ERROR"
        self.ssid, self.password = ssid, password
        return "OK"

    def zimodem_info(self, n):
        regs = self.s_registers
        if n == 0:
            self.send_info(self.zimodem_banner())
        elif n in (1, 5):
            every = n == 5
            text = f"ATB{self.card_baud}E{self.echo:d}Q{self.quiet:d}"
            if every or not self.quiet:
                text += f"V{self.verbose:d}X{self.long_results:d}"
            text += f"F{self.flow}" + ("H1" if self.busy_mode else "")
            cr, lf = bytes([regs[3]]), bytes([regs[4]])
            ends = (cr, cr + lf, lf + cr, lf)
            text += f"R{ends.index(self.line_end)}" if self.line_end in ends else ""
            text += ("&D&M" if every else "") + f"S0={regs[0]}"
            for reg in (2, 3, 4, 5):
                if every or regs[reg] != ZIMODEM_REGS[reg]:
                    text += f"S{reg}={regs[reg]}"
            text += f"S40={regs[40]}"
            for reg in (41, *range(43, 58), 60, 62, 63):
                if every or regs[reg] != ZIMODEM_REGS[reg]:
                    text += f"S{reg}={max(0, regs[reg])}"
            if every or self.petscii:
                text += f"&P{self.petscii:d}"
            self.zprint(text + ("&O0" if every else ""))
        elif n == 2:
            self.zprint(self.ip())
        elif n in (3, 9):
            self.zprint(self.ssid)
        elif n == 4:
            self.zprint(ZIMODEM_VERSION)
        elif n == 6:
            self.zprint(get_mac_address())
        else:
            return "ERROR"                    # 7, 8, 10, 11 (time, build...) too
        return "OK"

    def zimodem_register(self, value, n, number):
        reg, sep, setting = value.partition("=")
        if not sep:
            reg = n if number else atoi(value.partition("?")[0])
            if not number and "?" not in value:
                reg = 0
            if reg == 0 and value[:1] != "0":
                return "ERROR"
            self.zprint(str(self.s_registers.get(reg, 0)))
            return "OK"
        if not reg or not setting:
            return "ERROR"
        register, setting_n = atoi(reg), atoi(setting)
        if (register == 0 and reg != "0") or (setting_n == 0 and setting != "0"):
            return "ERROR"
        limits = {0: (0, 255), 2: (0, 255), 3: (0, 127), 4: (0, 127), 5: (0, 32), 40: (1, 1 << 31),
                  45: (0, 6), 60: (0, 1 << 31), 61: (1, 1 << 31)}
        low, high = limits.get(register, (None, None))
        if register == 42 or (low is not None and not low <= setting_n <= high):
            return "ERROR"
        if register in (41, 60, 62):
            setting_n = int(setting_n > 0)
        elif register == 63 and setting_n not in (1, 2, 3):
            setting_n = 0
        elif register == 43 and setting_n <= 0:
            setting_n = -1
        if register in self.s_registers:      # the others: OK, and nothing
            self.s_registers[register] = setting_n
        return None

    def zimodem_variable(self, value):
        name, sep, setting = value.partition("=")
        name, setting = name.strip().lower(), setting.strip()
        if not sep or not name or (not setting and name != "pass"):
            return "ERROR"
        if name == "ssid":
            self.ssid = setting
        elif name == "pass":
            self.password = setting
        elif name == "sb":
            return self.zimodem_baud(setting)
        elif name != "mdns":
            return "ERROR"
        return "OK"

    def zimodem_amp(self, ch, value, n, number):
        if ch == "k":
            if not number or n > FCT_DISABLED:
                return "ERROR"
            self.set_flow(FCT_RTSCTS if n == 3 else FCT_NORMAL if n == 4 else FCT_DISABLED)
        elif ch == "p":
            self.petscii = n > 0
        elif ch == "w":
            self.saved = {name: getattr(self, name) for name in self.ZIMODEM_SETTINGS}
            self.saved["regs"] = {r: self.s_registers[r] for r in ZIMODEM_SAVED_REGS}
            self.saved["baud"] = self.card_baud
            self.saved_wifi = (self.ssid, self.password)
        elif ch == "l":
            self.wifi_connected = False
            self.set_speed(self.saved.get("baud", PROFILES["zimodem"][2]))
            self.ssid, self.password = self.saved_wifi
            if self.ssid:
                self.zimodem_join(self.ssid, self.password)
            self.zimodem_reset()
            self.send_info(self.zimodem_banner())
        elif ch == "f":
            self.saved, self.saved_wifi = {}, ("", "")
            self.phonebook, self.phone_extras = {}, {}
            self.ssid = self.password = self.current_ssid = ""
            self.wifi_connected = False
            self.zimodem_reset()
            self.send_info(self.zimodem_banner())
            return "OK"
        elif ch in "dm" and ch:               # characters to split or drop packets on
            return "OK"
        elif ch == "s":
            reg, sep, setting = value.partition("=")
            return "OK" if sep and reg in ("40", "41", "42") and setting else "ERROR"
        else:
            return "ERROR"
        return None

    def execute(self, line, raw_line):
        print(f"[CMD] {raw_line.decode('ascii', errors='ignore')}")
        if line[:2].upper() != "AT":
            self.result("ERROR")
            return
        self.last_cmd = line
        s, i = line[2:], 0
        while i < len(s):
            ch = s[i].upper()
            i += 1
            if ch == " ":
                continue
            if ch == "D":
                self.dial(s[i:])
                return
            if ch == "W":
                self.wifi_command(s[i:])
                return
            if ch == "&":
                if i >= len(s):
                    self.result("ERROR")
                    return
                ch = "&" + s[i].upper()
                i += 1
            if ch == "S":
                # Parse S-register command block (e.g., Sn, Sn?, Sn=v, or ?/= shortcuts)
                sub = ""
                while i < len(s) and s[i].upper() not in "AEVWQROHZD&":
                    sub += s[i]
                    i += 1
                res = self.handle_s_register(sub.strip())
                if res is not None:
                    if res != "OK":
                        self.result(res)
                    return
                continue
            j = i
            while j < len(s) and s[j].isdigit():
                j += 1
            n = int(s[i:j]) if j > i else None
            i = j
            stop = self.apply(ch, n)
            if stop is not None:
                if stop:
                    self.result(stop)
                return
        self.result("OK")

    def handle_s_register(self, sub: str) -> str:
        """Handles ATSn, ATSn?, ATSn=v, AT=v, ATS?."""
        if not sub:
            reg = self.last_accessed_register
            val = self.s_registers.get(reg, 0)
            self.send_info([str(val)])
            return "OK"

        if "?" in sub:
            reg_str = sub.replace("?", "")
            reg = int(reg_str) if reg_str else self.last_accessed_register
            self.last_accessed_register = reg
            val = self.s_registers.get(reg, None)
            if val is None:
                return "ERROR"
            self.send_info([str(val)])
            return "OK"
        elif "=" in sub:
            parts = sub.split("=", 1)
            reg_str = parts[0].strip()
            try:
                val = int(parts[1].strip())
            except ValueError:
                return "ERROR"
            reg = int(reg_str) if reg_str else self.last_accessed_register
            self.last_accessed_register = reg
            if reg in self.s_registers:
                if reg == 10 and not 0 <= val <= 255:
                    return "ERROR"
                self.s_registers[reg] = val
                return "OK"
            return "ERROR"
        else:
            try:
                reg = int(sub)
            except ValueError:
                return "ERROR"
            if reg not in self.s_registers:
                return "ERROR"
            self.last_accessed_register = reg
            return "OK"

    def apply(self, ch, n):
        v = n or 0
        if ch == "E":
            self.echo = bool(v)
        elif ch == "V":
            self.verbose = bool(v)
        elif ch == "Q":
            self.quiet = bool(v)
        elif ch == "R":
            self.line_end = b"\r" if v == 0 else b"\r\n"
        elif ch == "&P":
            self.petscii = n is None or n == 1
        elif ch == "F":
            if v > FCT_DISABLED:
                return "ERROR"
            self.set_flow(v)
        elif ch == "&D":
            if v > 3:
                return "ERROR"
            self.dtr_mode = v
        elif ch == "&C":
            if v > 1:
                return "ERROR"
            self.dcd_mode = v
            self.update_dcd()
        elif ch == "&K":
            if v > 4:                      # Zimodem: 5 and 6 are refused
                return "ERROR"
            self.set_flow(FCT_RTSCTS if v == 3 else FCT_NORMAL if v == 4 else FCT_DISABLED)
        elif ch == "H":
            if v == 0:
                self.hang_up(explicit=True)
        elif ch in ("Z", "&F"):
            self.hang_up(explicit=True, reason="reset")
            self.reset_settings()
            self.update_dcd()
        elif ch == "I":
            return self.info(v)
        elif ch == "O":
            if not self.remote:
                return "NO CARRIER"
            self.to_stream()
            return "CONNECT"
        elif ch in IGNORED_COMMANDS or (ch.startswith("&") and ch[1] in IGNORED_AMP):
            pass
        else:
            return "ERROR"
        return None

    def set_flow(self, fct):
        self.flow = fct
        self.xon = True
        self.flush()

    def to_stream(self):
        """Into the call (ATD, ATO): its flow control replaces the ATF one,
        and output is released, as Zimodem's ZStream::switchTo does."""
        self.data_mode = True
        self.plus_count = 0
        self.last_rx = time.monotonic()
        self.set_flow(self.remote_flow)

    def info(self, n):
        if n == 0:
            wifi = f"CONNECTED ({self.current_ssid})" if self.wifi_connected else "DISCONNECTED"
            self.send_info([VERSION, f"WIFI: {wifi}", f"IP: {self.ip()}"])
        elif n == 2:
            self.send_info([f"{self.ip()}"])
        elif n == 3:
            self.send_info([f"CONNECTED TO AP: {self.current_ssid}" if self.wifi_connected
                            else "NOT CONNECTED (IP UNASSIGNED)"])
        elif n == 6:
            self.send_info([f"MAC: {get_mac_address()}"])
        else:
            return "ERROR"
        return None

    def wifi_command(self, rest):
        rest = rest.strip()
        if not rest:
            nets = self.read_wifi_list()
            if nets:
                self.send_info([f"{ssid} RSSI:{rssi} {enc}".rstrip() for ssid, rssi, enc in nets])
            self.result("OK")
        elif rest == "0":
            self.hang_up()
            self.wifi_connected = False
            self.current_ssid = ""
            self.result("OK")
        elif rest.startswith('"') and rest.count('"') >= 2:
            inner = rest[1:rest.rfind('"')]
            ssid, _, password = inner.partition(",")
            ssid = ssid.strip()
            if not ssid:
                self.result("ERROR")
                return
            nets = {n[0]: n for n in self.read_wifi_list()}
            if nets and ssid not in nets:
                self.send_info(["NETWORK NOT FOUND"])
                self.result("ERROR")
                return
            if ssid in nets and nets[ssid][2] == "*" and not password:
                self.send_info(["PASSWORD REQUIRED"])
                self.result("ERROR")
                return
            self.hang_up()
            self.send_info([f"CONNECTING TO {ssid}..."])
            time.sleep(1)
            self.current_ssid = ssid
            self.wifi_connected = True
            self.send_info([f"CONNECTED (IP: {self.ip()})"])
            self.result("OK")
        else:
            self.result("ERROR")

    # ---------- dialling ----------

    def should_proxy(self, host, port, modifier, from_phonebook=False):
        return (self.proxy is not None and not from_phonebook
                and port == 80 and "S" not in modifier)

    def resolve(self, target):
        """host, port, modifiers: the dial modifiers (P PETSCII, X XON/XOFF,
        R RTS/CTS, S TLS, the others accepted): the whole string is tried first,
        then with one modifier taken off the front, two, ... so a host such
        as retro.example.org is not cut."""
        target = target.strip().rstrip(";").strip()
        k = 0
        while k < len(target) and target[k].upper() in DIAL_MODIFIERS:
            k += 1
        candidates = [(target[i:].strip(), target[:i].upper()) for i in range(k + 1)]
        self.resolve_error = None
        if self.proxy and target[:1].upper() == "T":
            candidates.sort(key=lambda item: (item[0].strip('"').strip() not in self.phonebook,
                                              not item[1].startswith("T"), len(item[1])))
        else:
            candidates.sort(key=lambda item: item[0].strip('"').strip() not in self.phonebook)
        for cand, modifier in candidates:
            cand = cand.strip('"').strip()
            if not cand or '"' in cand:
                continue
            from_phonebook = cand in self.phonebook
            if from_phonebook:
                cand = self.phonebook[cand]
            elif cand.isdigit():
                continue
            host, port = cand, 23
            if ":" in cand:
                host, port_str = cand.rsplit(":", 1)
                if not port_str.isdigit():
                    continue
                port = int(port_str)
            if not host or not 1 <= port <= 65535:
                continue
            if self.should_proxy(host, port, modifier, from_phonebook):
                if not any(c.isspace() or c in '/?#@"' for c in host):
                    return host, port, modifier, from_phonebook
                continue
            try:
                socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except (socket.gaierror, UnicodeError) as e:
                self.resolve_error = (f"{host}:{port}", f"{host}: {e}")
                continue
            return host, port, modifier, from_phonebook
        return None

    def dial(self, rest):
        if self.remote:
            self.result("ERROR")
            return
        if not self.wifi_connected:
            self.result("NO CARRIER")
            return
        found = self.resolve(rest)
        if not found:
            if self.resolve_error:
                target, why = self.resolve_error
                print(f"[-] Cannot resolve dialing {target!r} ({why})")
            else:
                print(f"[-] Cannot resolve dial string {rest!r}")
            self.result("NO CARRIER")
            return
        host, port, modifier, from_phonebook = found
        if "P" in modifier:
            self.petscii = True
        if "R" in modifier or ("X" not in modifier and self.flow == FCT_RTSCTS):
            flow = FCT_RTSCTS
        elif "X" in modifier:
            flow = FCT_NORMAL
        else:
            flow = FCT_DISABLED
        self.send_info([f"DIALING {host}:{port}..."])
        proxied = self.should_proxy(host, port, modifier, from_phonebook)
        use_telnet = not proxied and (self.telnet_mode == "on" or (self.telnet_mode == "auto" and port == 23))
        if not self.connect(host, port, "S" in modifier, flow, proxied, TelnetFilter if use_telnet else None):
            self.result("NO CARRIER")

    def connect(self, host, port, tls, flow, proxied, telnet):
        """Place the call: data mode and CONNECT, or False."""
        endpoint = self.proxy if proxied else (host, port)
        if proxied:
            self.log_event(f"proxy route {host}:{port} -> {endpoint[0]}:{endpoint[1]}")
        try:
            if not host:
                raise ValueError("no host")
            self.remote = socket.create_connection(endpoint, timeout=self.connect_timeout)
            if tls:
                self.remote = self.tls.wrap_socket(self.remote, server_hostname=host)
            self.remote.setblocking(False)
        except (OSError, ValueError, OverflowError) as e:
            print(f"[-] Connection failed to {host}:{port} -> {e}")
            if self.remote:
                self.remote.close()
            self.remote = None
            return False
        self.proxy_target = (host, port) if proxied else None
        self.proxy_buffer.clear()
        self.proxy_request_sent = False
        self.telnet = telnet() if telnet else None
        self.remote_flow = flow
        self.call_t0 = time.monotonic()
        self.log_event(f"call to {host}:{port} up, data mode")
        self.to_stream()
        print(f"[+] Connected to {host}:{port}" + (" (telnet)" if telnet else "")
              + (" (tls)" if tls else ""))
        self.update_dcd()
        self.result("CONNECT")
        return True

    def cancel_output(self, reason):
        wire_before = len(self.throttle.wire)
        dropped = self.throttle.discard_payload()
        self.xon = True
        self.debug(f"{reason} rx_queued_discarded={dropped} "
                   f"wire_bytes_discarded={wire_before - len(self.throttle.wire)}")

    def hang_up(self, explicit=False, reason="ATH"):
        self.rx_paused = False
        if explicit:
            self.cancel_output(f"HANGUP reason={reason} tx_discarded="
                               f"{len(self.remote_tx) + len(self.proxy_tx) + len(self.proxy_buffer)}")
        self.carrier_loss_deadline = None
        self.eof_at = None
        self.remote_tx.clear()
        self.proxy_tx.clear()
        self.tx_failed = False
        if self.remote or self.data_mode:
            self.log_event(f"hang up, {len(self.throttle.queue)} bytes still queued for the machine")
        if self.remote:
            if self.proxy_target:
                try:
                    self.remote.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                self.remote.close()
            except OSError:
                pass
            self.remote = None
            print("[*] Hung up")
        self.telnet = None
        self.proxy_target = None
        self.proxy_buffer.clear()
        self.proxy_request_sent = False
        self.data_mode = False
        self.plus_count = 0
        self.update_dcd()

    # ---------- data mode ----------

    def client_data(self, data, now):
        if self.profile in ("sixfour", "zimodem", "ultimate64"):
            # the cards pass +++ on to the host, and only watch for it
            out = bytearray()
            for b in data:
                self.watch_escape(b, now)
                if self.flow_byte(b):
                    continue
                if self.petscii and not self.proxy_target:
                    b = b & 127 if self.profile == "sixfour" else petscii_to_ascii_byte(b)
                out.append(b)
            if out:
                self.to_remote(bytes(out))
            return
        out = bytearray()
        esc_char = self.s_registers.get(2, ord('+'))
        jiffies = self.s_registers.get(12, 50)
        guard_time = jiffies * 0.02  # 1 jiffy = 20ms

        for idx, b in enumerate(data):
            guard_ok = self.plus_count > 0 or (idx == 0 and now - self.last_rx >= guard_time)
            if b == esc_char and self.plus_count < 3 and guard_ok:
                self.plus_count += 1
                continue
            if self.plus_count:
                out += bytes([esc_char]) * self.plus_count
                self.plus_count = 0
            if self.flow_byte(b):
                continue
            out.append(petscii_to_ascii_byte(b) if self.petscii and not self.proxy_target else b)
        self.last_rx = now
        if out:
            self.to_remote(bytes(out))

    def watch_escape(self, b, now):
        """Count the escape characters, each firmware in its own way."""
        if b != self.s_registers.get(2, 43):
            self.plus_count = 0
        elif self.profile != "zimodem":       # no silence needed before
            self.plus_count += 1
            if self.profile == "ultimate64" and self.plus_count != 3:
                return                        # the time runs from the third one
        elif now - self.last_rx > ESCAPE_SECONDS:
            self.plus_count = 1
        elif self.plus_count:
            self.plus_count = (self.plus_count + 1) % 4
        self.last_rx = now

    def escaped(self, now):
        if self.profile == "zimodem":
            done = self.plus_count == 3 and now - self.last_rx > ESCAPE_SECONDS
        elif self.profile == "ultimate64":
            done = self.plus_count == 3 and now - self.last_rx >= self.s_registers[12] / 50
        else:
            done = self.plus_count >= 3 and now - self.last_rx > 1.0
        if done:
            self.plus_count = 0
        return done

    def check_escape(self, now):
        if self.profile in ("sixfour", "zimodem", "ultimate64"):
            if self.escaped(now):
                self.log_event(f"+++ escape, command mode, {len(self.throttle.queue)} bytes "
                               "still queued for the machine")
                self.data_mode = False
                self.result("OK")
                if self.profile == "zimodem" and self.s_registers[63]:
                    self.hang_up()            # S63: no way back to the call
            return
        jiffies = self.s_registers.get(12, 50)
        guard_time = jiffies * 0.02
        if self.plus_count and now - self.last_rx >= guard_time:
            count, self.plus_count = self.plus_count, 0
            if count == 3:
                print("[*] Escape sequence, command mode (call kept, ATO resumes)")
                self.log_event(f"+++ escape, command mode, {len(self.throttle.queue)} bytes "
                               "still queued for the machine")
                self.data_mode = False
                self.result("OK")
            else:
                esc_char = self.s_registers.get(2, ord('+'))
                self.to_remote(bytes([esc_char]) * count)

    def rewrite_proxy_request(self, header):
        lines = header.split(b"\r\n")
        parts = lines[0].split()
        if (len(parts) != 3 or parts[0] not in (b"GET", b"HEAD")
                or parts[2] not in (b"HTTP/1.0", b"HTTP/1.1")):
            raise ValueError("unsupported HTTP request")
        method, target, _ = parts
        host, port = self.proxy_target
        authority = host.encode("ascii")
        if target.startswith(b"/"):
            target = b"http://" + authority + target
        else:
            url = urlsplit(target.decode("ascii"))
            if url.scheme != "http" or not url.hostname or url.username or url.password or url.fragment:
                raise ValueError("invalid HTTP target")
            authority = url.netloc.encode("ascii")
        headers = []
        for line in lines[1:]:
            if not line:
                continue
            name, sep, value = line.partition(b":")
            if not sep or not name or any(c <= 32 or c >= 127 for c in name):
                raise ValueError("invalid HTTP header")
            key = name.lower()
            if key == b"transfer-encoding" or (key == b"content-length" and value.strip() != b"0"):
                raise ValueError("request body unsupported")
            if key not in (b"host", b"connection", b"proxy-connection", b"proxy-authorization", b"keep-alive", b"content-length"):
                headers.append(line)
        return b"\r\n".join([method + b" " + target + b" HTTP/1.0",
                              b"Host: " + authority, b"Connection: close", *headers, b"", b""])

    def to_remote(self, data):
        self.debug("SERIAL PAYLOAD", data)
        if self.eof_at is not None or self.tx_failed:
            return  # TCP carrier is gone; keep modem state until S10 expires
        if self.proxy_target:
            if self.proxy_request_sent:
                return  # one request per call
            self.proxy_buffer.extend(data)
            end = self.proxy_buffer.find(b"\r\n\r\n")
            if (end < 0 and len(self.proxy_buffer) > PROXY_HEADER_LIMIT) or end > PROXY_HEADER_LIMIT:
                self.hang_up()
                self.result("NO CARRIER")
                return
            if end < 0:
                return
            try:
                data = self.rewrite_proxy_request(bytes(self.proxy_buffer[:end]))
            except (ValueError, UnicodeError):
                self.hang_up()
                self.result("NO CARRIER")
                return
            self.proxy_buffer.clear()
            self.proxy_request_sent = True
            self.proxy_tx.extend(data)
            return
        if self.telnet:
            data = data.replace(b"\xff", b"\xff\xff")
        self.queue_remote(data)

    def queue_remote(self, data):
        if self.tx_failed or self.eof_at is not None:
            return
        if len(self.remote_tx) + len(data) > self.tx_buffer:
            self.debug("TCP TX queue overflow; aborting call")
            self.hang_up(explicit=True, reason="TX overflow")
            self.result("NO CARRIER")
            return
        self.remote_tx.extend(data)

    def pump_remote(self):
        if not self.remote or not (self.remote_tx or self.proxy_tx) or self.tx_failed:
            return
        try:
            queue = self.proxy_tx if self.proxy_tx else self.remote_tx
            n = self.remote.send(queue)
            if not n:
                raise OSError("remote socket closed")
            self.debug("TCP TX", bytes(queue[:n]))
            del queue[:n]
        except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
            return
        except OSError as exc:
            self.debug(f"TCP TX ERROR {exc!r}; awaiting receive EOF")
            self.remote_tx.clear()
            self.proxy_tx.clear()
            self.tx_failed = True

    def start_carrier_loss(self):
        if self.eof_at is not None:
            return
        self.eof_at = time.monotonic()
        self.throttle.last_progress = self.eof_at
        if self.carrier_loss == "drain":
            self.debug(f"DRAIN START pending={len(self.throttle.queue)}")
        self.remote_tx.clear()
        self.proxy_tx.clear()
        self.check_carrier_loss(self.eof_at)

    def check_carrier_loss(self, now):
        if self.eof_at is None:
            return
        pending = bool(self.throttle.queue or self.throttle.controls or self.throttle.wire)
        if self.carrier_loss_deadline is None:
            if self.carrier_loss == "drain" and pending:
                idle = self.drain_idle_timeout
                if idle is not None and now - self.throttle.last_progress >= idle:
                    self.cancel_output("DRAIN IDLE TIMEOUT")
                elif self.drain_timeout is None or now - self.eof_at < self.drain_timeout:
                    return
                else:
                    self.debug("DRAIN TIMEOUT preserving queued output")
            elif self.carrier_loss == "drain":
                self.debug("DRAIN COMPLETE")
            # (the Ultimate has an S10, but doesn't use it)
            delay = (self.default_s10 or 0) if self.profile == "ultimate64" else self.s_registers.get(10, 0)
            self.carrier_loss_deadline = float("inf") if delay == 255 else now + delay / 10
            self.debug(f"S10 carrier loss: register={delay} pending={len(self.throttle.queue)}")
        if now >= self.carrier_loss_deadline:
            self.debug(f"S10 expired pending={len(self.throttle.queue)}")
            streaming = self.data_mode
            self.hang_up()
            if self.profile == "zimodem" and not streaming:
                self.zimodem_lost()
            else:
                self.result("NO CARRIER")

    def remote_room(self):
        used = len(self.throttle.queue) + len(self.throttle.wire)
        paused = used >= self.rx_buffer or (self.held() and self.profile == "zimodem")
        if paused != self.rx_paused:
            self.rx_paused = paused
            state = "PAUSED" if paused else "RESUMED"
            self.debug(f"TCP RX {state} buffer={used}/{self.rx_buffer}")
        return not paused

    def remote_data(self):
        remote = self.remote
        try:
            remote.setblocking(False)
            size = min(self.read_size, self.rx_buffer - len(self.throttle.queue) - len(self.throttle.wire))
            if self.profile == "zimodem" and not self.data_mode:
                size = min(255, self.s_registers[40])
            data = remote.recv(size)
        except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
            return
        except OSError as exc:
            self.debug(f"TCP RX ERROR {exc!r}")
            data = b""
        if not data:
            self.debug(f"TCP EOF pending={len(self.throttle.queue)} held={self.held()}")
            print("[*] Remote host closed connection.")
            self.log_event("the remote host closed the call")
            self.start_carrier_loss()
            return
        self.debug("TCP RX", data)
        if self.trace:
            self.trace.write(data)
            self.trace.flush()
        if self.profile == "zimodem" and not self.data_mode:
            self.zprint(f"[ {self.connection} {len(data)} {crc8(data)} ]")
            self.out(ascii_to_petscii(data) if self.petscii else data, payload=True)
            return
        if self.telnet:
            data, reply = self.telnet.feed(data)
            if reply:
                self.queue_remote(reply)
                if not self.remote:
                    return
        if data:
            if self.petscii and not self.proxy_target and self.profile != "sixfour":
                data = ascii_to_petscii(data)
            self.out(data, payload=True)

    # ---------- server ----------

    def run_session(self, client, server):
        self.client = client
        client.setblocking(False)
        self.ip232 = IP232()
        self.dtr = False
        self.dcd = None
        self.cmdbuf.clear()
        self.at_state = 0
        self.after_space = None
        self.throttle = Throttle(self.baud)
        self.update_dcd()
        self.data_mode = False
        banner = self.session_banner()
        if banner:
            self.send_info(banner)
        self.switch_to = None
        while True:
            watch = [server]
            if self.listener is not None and self.caller is None:
                watch.append(self.listener)
            room = self.tx_buffer - len(self.remote_tx)
            if not self.data_mode or room >= 8:
                watch.append(client)
            # in command mode Zimodem shows what the host sends as packets,
            # the Ultimate goes on relaying it, the others leave it waiting
            receiving = self.data_mode or self.profile in ("zimodem", "ultimate64")
            reading_remote = (self.remote and receiving and self.eof_at is None
                              and self.remote_room())
            if reading_remote:
                watch.append(self.remote)
            timeout = 0.05
            if self.carrier_loss_deadline is not None:
                timeout = min(timeout, max(0, self.carrier_loss_deadline - time.monotonic()))
            due = None if self.held() else self.throttle.wait()
            writers = []
            if due is not None:
                if due <= 0:
                    writers.append(client)
                else:
                    timeout = min(timeout, due)
            if self.remote and (self.remote_tx or self.proxy_tx):
                writers.append(self.remote)
            pending = (reading_remote and isinstance(self.remote, ssl.SSLSocket)
                       and self.remote.pending() > 0)
            if pending:
                timeout = 0
            readable, writable, _ = select.select(watch, writers, [], timeout)
            now = time.monotonic()
            # A machine that closes its line and opens it again at once (VICE's
            # UP9600 at a reset) isn't a second one: first read the old line
            # to its end
            if server in readable and client not in readable:
                other, addr = server.accept()
                print(f"[-] Rejected {addr}: busy")
                try:
                    other.sendall(b"\r\nBUSY\r\n")
                finally:
                    other.close()
            if self.data_mode:
                self.check_escape(now)
            if client in readable:
                try:
                    data = client.recv(min(1024, max(1, (room - 3) // 2)) if self.data_mode else 1)
                except BlockingIOError:
                    continue
                self.debug("SERIAL RX WIRE", data)
                if not data:
                    break
                events = self.ip232.feed(data) if self.ip232_enabled else (data,)
                for event in events:
                    if isinstance(event, bool):
                        self.set_dtr(event)
                        continue
                    data = event
                    for k, b in enumerate(data):
                        if self.data_mode:
                            self.client_data(data[k:], now)
                            break
                        self.log_bytes("in", bytes([b]))
                        if b == 13:
                            self.log_flush(force=True)
                        self.command_byte(b)
            receiving = self.data_mode or self.profile in ("zimodem", "ultimate64")
            if reading_remote and self.remote and receiving and (pending or self.remote in readable):
                self.remote_data()
            if self.remote and (self.remote_tx or self.proxy_tx):
                self.pump_remote()
            self.flush()
            self.check_carrier_loss(time.monotonic())
            self.check_switch(time.monotonic())
            if self.switch_to is None:
                self.check_calls(time.monotonic())
            if self.data_mode:
                self.check_escape(time.monotonic())
            elif self.profile == "zimodem":
                self.zimodem_escape(time.monotonic())
            if self.next_dial is not None and not self.remote:
                target, self.next_dial = self.next_dial, None
                self.ultimate_dial(target)
            self.log_flush()

    def serve(self, bind, port):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((bind, port))
        server.listen(4)
        server.settimeout(1.0)
        print(f"[*] {VERSION} listening on {bind}:{port}, {self.baud} baud, "
              f"Wi-Fi: {self.current_ssid or 'not connected'}, "
              f"serial: {'IP232' if self.ip232_enabled else 'raw TCP'}")
        if self.profile_selected:
            print(f"[*] Profile: {self.profile}")
        if self.proxy:
            print(f"[*] HTTP proxy: {self.proxy[0]}:{self.proxy[1]} (port 80, excluding phonebook)")
        if self.trace:
            print(f"[*] Remote stream trace -> {self.trace.name}")
        if self.log:
            print("[*] Logging commands and replies (MC> machine, <MOD modem)")
        if self.wrong_speed:
            print(f"[*] Wrong serial speed ({self.wrong_speed}) until AT$SB sets one")
        self.update_listener()
        try:
            while True:
                try:
                    client, addr = server.accept()
                except socket.timeout:
                    continue
                print(f"[+] Connection accepted from {addr}")
                client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                try:
                    self.run_session(client, server)
                except OSError as e:
                    print(f"[-] Session error: {e}")
                finally:
                    self.client = None
                    self.hang_up()
                    client.close()
                    print(f"[-] Connection closed for {addr}")
        except KeyboardInterrupt:
            print("\n[*] Shutting down...")
        finally:
            self.hang_up()
            self.close_listener()
            server.close()
            if self.trace:
                self.trace.close()


def parse_proxy(value):
    host, sep, port = value.rpartition(":")
    if not sep or not host or not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535 or any(c.isspace() or c in "/?#@" for c in host):
        raise argparse.ArgumentTypeError("expected HOST:PORT")
    return host, int(port)


def main():
    p = argparse.ArgumentParser(description="tcpser-style Wi-Fi modem emulator for retro computers")
    p.add_argument("-v", type=int, default=25232, help="TCP port the retro machine connects to (default 25232)")
    p.add_argument("-s", type=int, default=None, help="Baud rate override (0 = unlimited)")
    p.add_argument("--bind", default="127.0.0.1",
                   help="Address to listen on (default 127.0.0.1; 0.0.0.0 exposes the relay to your network)")
    p.add_argument("--ssid", help="Start already joined to this Wi-Fi SSID")
    p.add_argument("-n", action="append",
                   help="Opt in to phonebook: @file (or file), or number=host:port; can repeat. No phonebook is loaded by default")
    p.add_argument("--timeout", type=float, default=5.0, help="Dial timeout in seconds (default 5)")
    p.add_argument("--telnet", choices=["auto", "on", "off"], default="auto",
                   help="Telnet negotiation: auto = as the profile does: port 23 (generic), ATDT "
                        "(zimodem), ATNET1 (sixfour), never (ultimate64)")
    p.add_argument("--verify-tls", action="store_true",
                   help="Check certificates on secure calls (ATDS); Zimodem doesn't, so off by default")
    p.add_argument("--trace", help="Append the raw remote stream to this file")
    p.add_argument("--debug-io", action="store_true",
                   help="Log raw bidirectional I/O, queue sizes and IP232 events (may contain secrets)")
    p.add_argument("--log", action="store_true",
                   help="Print what the machine sends in command mode and the modem's own "
                        "replies (echo, results, messages), with mode changes")
    p.add_argument("--ip232", dest="ip232", action="store_true", default=True,
                   help="Enable IP232 on the serial TCP port (default, like tcpser)")
    p.add_argument("--no-ip232", dest="ip232", action="store_false",
                   help="Use raw TCP serial data instead")
    p.add_argument("--proxy", type=parse_proxy, metavar="HOST:PORT",
                   help="HTTP proxy for port 80 calls (phonebook and TLS bypass it)")
    p.add_argument("--profile", choices=PROFILES, default=None,
                   help="generic (default): a classic Hayes AT modem, not a card; the others: "
                        "that Wi-Fi modem, as its firmware answers")
    p.add_argument("--listen", type=int, metavar="PORT",
                   help=f"sixfour: port for incoming calls (default {SIXFOUR_PORT}, 0 = none)")
    p.add_argument("--listen-bind", metavar="ADDRESS",
                   help="sixfour: address for incoming calls (default 127.0.0.1; 0.0.0.0 lets your network call)")
    p.add_argument("--wrong-speed", choices=["garbage", "silent"],
                   help="sixfour: act like a card at another serial speed until AT$SB sets one")
    p.add_argument("--rx-buffer", type=int, help="Remote-to-machine payload threshold")
    p.add_argument("--tx-buffer", type=int, help="Machine-to-remote queue capacity")
    p.add_argument("--carrier-loss", choices=["eof", "drain"])
    p.add_argument("--drain-idle-timeout", type=float, metavar="SEC",
                   help="Discard pending call data after SEC without payload writes during EOF drain (default off)")
    p.add_argument("--drain-timeout", type=float, help="Maximum wait before scheduling carrier loss")
    p.add_argument("--dcd", choices=["always", "call"],
                   help="DCD always on (ultimate64, its default setting) or on during a call (the others)")
    p.add_argument("--s10", type=int, help="Enable/override S10 (0–255)")
    p.add_argument("--eol", choices=["cr", "crlf"])
    args = p.parse_args()
    if any(v is not None and v < 8 for v in (args.rx_buffer, args.tx_buffer)):
        p.error("buffer sizes must be at least 8")
    if args.profile != "sixfour" and (args.listen or args.listen_bind or args.wrong_speed):
        p.error("--listen, --listen-bind and --wrong-speed need --profile sixfour")
    if args.listen is not None and not 0 <= args.listen <= 65535:
        p.error("listen port must be 0-65535")
    if args.s is not None and args.s < 0:
        p.error("baud must be nonnegative")
    if args.s10 is not None and not 0 <= args.s10 <= 255:
        p.error("S10 must be 0–255")
    if args.drain_idle_timeout is not None and not 0 <= args.drain_idle_timeout < float("inf"):
        p.error("drain idle timeout must be finite and nonnegative")
    if args.drain_timeout is not None and not 0 <= args.drain_timeout < float("inf"):
        p.error("drain timeout must be finite and nonnegative")

    create_default_files()
    WiFiModem(args).serve(args.bind, args.v)


if __name__ == "__main__":
    main()