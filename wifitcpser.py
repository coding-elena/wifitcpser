#!/usr/bin/env python3
"""
C64-WIFI-MODEM-EMU - a tcpser-style Commodore 64 Wi-Fi modem card emulator.

This program emulates a C64 Wi-Fi modem card with a Zimodem-compatible
firmware interface for Hayes-style AT commands, as well as a WiFi SIXFOUR
(c64wifi2021) command profile via --profile sixfour. It implements a
practical subset of those command interfaces; it is not the original firmware.

The retro computer (or an emulator such as VICE with its RS-232 interface
pointed at this TCP port) talks to this program as if it were the serial
line of a Wi-Fi modem card. AT commands are handled locally; ATD opens an
outgoing TCP connection and relays data both ways, paced at the set baud.

Commands (zimodem / generic / ultimate64)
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

Commands (sixfour)
  AT?                     command help summary
  ATI  AT&V  AT&W         status / settings / save settings
  AT$SSID=...  AT$PASS=.. set Wi-Fi SSID / password
  ATC0 / ATC1             disconnect / connect Wi-Fi
  AT$SB=...               ignored (no-op), replies OK
  ATDT host[:port]        dial TCP host (default port 23)
  ATDSn                   dial phonebook entry n (0-9)
  ATGEThttp(s)://...      HTTP/HTTPS GET, streaming response body
  AT&K0/1/2               0: none, 1: RTS/CTS, 2: XON/XOFF
  AT&P0/1                 pin polarity (0=INV, 1=NORM)
Several commands can share one line, e.g. ATE0V1Q0.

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
import select
import socket
import ssl
import time
from urllib.parse import urlsplit

WIFI_LIST_FILE = "wifi_list.txt"
DEFAULT_PHONEBOOK_FILE = "phonebook.txt"
VERSION = "C64-WIFI-MODEM-EMU V1.3.0"
ZIMODEM_VERSION = "Zimodem Firmware v4.0.3"
ZIMODEM_HW_INFO = "sdk=2.2.2-dev(38a443e) chipid=1458190 cpu@80 totsize=4096k ssize=360k fsize=1907k speed=40m"
SIXFOUR_VERSION = "WiFi SIXFOUR (c64wifi2021)"

RESULT_CODES = {"OK": 0, "CONNECT": 1, "RING": 2, "NO CARRIER": 3,
                "ERROR": 4, "BUSY": 7, "NO ANSWER": 8}
# Accepted and ignored, so common terminal init strings don't fail.
IGNORED_COMMANDS = set("BCLMNXY")
IGNORED_AMP = set("CDSW")
# Zimodem's FlowControlType values: ATFn sets n
FCT_RTSCTS, FCT_NORMAL, FCT_AUTOOFF, FCT_MANUAL, FCT_DISABLED = range(5)
XON, XOFF = 0x11, 0x13
DIAL_MODIFIERS = ",EXPRTS+"   # Zimodem's ATD modifiers
PROXY_HEADER_LIMIT = 16384
OUT_BUFSIZE = 4096            # Zimodem's serial output buffer

# Telnet protocol bytes
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
OPT_ECHO, OPT_SGA = 1, 3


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
    "sixfour": (8192, 8192, 300, "drain", 14, "crlf"),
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
        self.throttle = Throttle(self.baud)
        self.read_size = self.throttle.batch * 2 if self.throttle.cps else 4096

        self.phonebook = {}
        self.load_phonebook(args.n or [])

        # Wi-Fi state survives client reconnects, like a powered-on card.
        self.wifi_connected = bool(args.ssid)
        self.current_ssid = args.ssid or ""
        self.pending_ssid = args.ssid or ""
        self.pending_pass = ""
        self.pin_polarity = 1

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
        self.dtr_mode = 2
        self.dcd_mode = 1
        self.echo = True
        self.verbose = True
        self.quiet = False
        self.line_end = b"\r" if self.default_eol == "cr" else b"\r\n"
        self.petscii = False
        self.flow = FCT_DISABLED
        self.xon = True
        self.pin_polarity = 1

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
        if self.wifi_connected:
            status = f"CONNECTED TO {self.current_ssid} ({self.ip()})"
        else:
            status = "INITIALIZED"
        return [ZIMODEM_VERSION, ZIMODEM_HW_INFO, status, "READY"]

    def session_banner(self):
        if self.profile == "ultimate64":
            return []
        if self.profile == "zimodem":
            return self.zimodem_banner()
        if self.profile == "sixfour":
            status = f"WIFI: {self.current_ssid} ({self.ip()})" if self.wifi_connected else "WIFI: DISCONNECTED"
            return [SIXFOUR_VERSION, status, "READY"]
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
        self.throttle.payload.extend(bytes([payload]) * len(data))
        self.throttle.queue += data
        self.flush()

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
        if self.verbose:
            self.send_raw(self.line_end + name.encode() + self.line_end)
        else:
            self.send_raw(f"{RESULT_CODES.get(name, 4)}\r".encode())

    # ---------- command mode ----------

    def command_byte(self, raw):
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

    def execute_sixfour(self, line):
        body = line[2:].lstrip()
        upper = body.upper()

        if upper.startswith("GET"):
            url_str = body[3:].strip()
            self.http_get(url_str)
            return

        if upper.startswith("$SB"):
            # Explicitly ignored: no baud or throttle change, reply OK.
            self.result("OK")
            return

        if upper.startswith("$SSID="):
            self.pending_ssid = body[6:].strip().strip('"')
            self.result("OK")
            return

        if upper.startswith("$PASS="):
            self.pending_pass = body[6:].strip().strip('"')
            self.result("OK")
            return

        if upper in ("C0", "C1"):
            if upper == "C0":
                self.hang_up()
                self.wifi_connected = False
                self.current_ssid = ""
                self.result("OK")
            else:
                ssid = self.pending_ssid or self.current_ssid
                if not ssid:
                    self.result("ERROR")
                    return
                nets = {n[0]: n for n in self.read_wifi_list()}
                if nets and ssid not in nets:
                    self.send_info(["NETWORK NOT FOUND"])
                    self.result("ERROR")
                    return
                if ssid in nets and nets[ssid][2] == "*" and not self.pending_pass:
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
            return

        if upper == "?":
            self.send_info([
                "AT?          : HELP",
                "ATI          : INFO",
                "AT$SSID=...  : SET SSID",
                "AT$PASS=...  : SET PASS",
                "ATC0 / ATC1  : WIFI OFF / ON",
                "AT$SB=...    : SET BAUD (NO-OP)",
                "AT&K0/1/2    : FLOW NONE/HW/SW",
                "AT&P0/1      : PIN POLARITY",
                "AT&V / AT&W  : VIEW / SAVE",
                "ATDT / ATDSn : DIAL / SPEED DIAL",
                "ATGET<URL>   : HTTP/HTTPS GET",
                "+++          : COMMAND MODE",
            ])
            self.result("OK")
            return

        # Speed dial ATDSn (0-9)
        if upper.startswith("DS") and len(upper) > 2 and upper[2:].isdigit():
            slot = upper[2:]
            target = self.phonebook.get(slot) or self.phonebook.get("S" + slot)
            if not target:
                self.result("NO CARRIER")
                return
            self.dial(target)
            return

        # Standard chained AT commands with SIXFOUR overrides
        s, i = body, 0
        while i < len(s):
            ch = s[i].upper()
            i += 1
            if ch == " ":
                continue
            if ch == "D":
                self.dial(s[i:])
                return
            if ch == "&":
                if i >= len(s):
                    self.result("ERROR")
                    return
                amp_ch = "&" + s[i].upper()
                i += 1
                j = i
                while j < len(s) and s[j].isdigit():
                    j += 1
                n = int(s[i:j]) if j > i else None
                i = j
                if amp_ch == "&K":
                    v = n or 0
                    if v == 0:
                        self.set_flow(FCT_DISABLED)
                    elif v == 1:
                        self.set_flow(FCT_RTSCTS)
                    elif v == 2:
                        self.set_flow(FCT_NORMAL)
                    else:
                        self.result("ERROR")
                        return
                    continue
                if amp_ch == "&P":
                    v = 1 if n is None else n
                    if v not in (0, 1):
                        self.result("ERROR")
                        return
                    self.pin_polarity = v
                    continue
                if amp_ch == "&V":
                    flow_name = {FCT_DISABLED: "NONE", FCT_RTSCTS: "HW", FCT_NORMAL: "SW"}.get(self.flow, "NONE")
                    self.send_info([
                        f"BAUD: {self.baud}",
                        f"SSID: {self.pending_ssid or self.current_ssid or 'NONE'}",
                        f"FLOW: {flow_name}",
                        f"PIN POLARITY: {self.pin_polarity}",
                        f"ECHO: {int(self.echo)} VERBOSE: {int(self.verbose)}",
                    ])
                    continue
                if amp_ch == "&W":
                    continue
                stop = self.apply(amp_ch, n)
                if stop is not None:
                    if stop:
                        self.result(stop)
                    return
                continue

            j = i
            while j < len(s) and s[j].isdigit():
                j += 1
            n = int(s[i:j]) if j > i else None
            i = j
            if ch == "I":
                self.send_info([
                    SIXFOUR_VERSION,
                    f"BAUD: {self.baud}",
                    f"WIFI: {'CONNECTED (' + self.current_ssid + ')' if self.wifi_connected else 'DISCONNECTED'}",
                    f"IP: {self.ip()}",
                    f"MAC: {get_mac_address()}",
                ])
                continue
            stop = self.apply(ch, n)
            if stop is not None:
                if stop:
                    self.result(stop)
                return

        self.result("OK")

    def execute(self, line, raw_line):
        print(f"[CMD] {raw_line.decode('ascii', errors='ignore')}")
        if line[:2].upper() != "AT":
            self.result("ERROR")
            return
        self.last_cmd = line
        if self.profile == "sixfour":
            self.execute_sixfour(line)
            return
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
            if self.profile == "zimodem":
                self.send_info(self.zimodem_banner())
            else:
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

    # ---------- HTTP/HTTPS GET (SIXFOUR ATGET) ----------

    def http_get(self, raw_url):
        if not self.wifi_connected:
            self.result("NO CARRIER")
            return
        url = raw_url.strip().strip('"')
        if not url.lower().startswith(("http://", "https://")):
            url = "http://" + url
        try:
            parsed = urlsplit(url)
        except ValueError:
            self.result("ERROR")
            return
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        if scheme not in ("http", "https") or not host:
            self.result("ERROR")
            return
        default_port = 443 if scheme == "https" else 80
        port = parsed.port or default_port
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        use_proxy = self.proxy is not None and scheme == "http" and port == 80
        endpoint = self.proxy if use_proxy else (host, port)
        req_target = url if use_proxy else path
        request = (
            f"GET {req_target} HTTP/1.0\r\n"
            f"Host: {host if port == default_port else f'{host}:{port}'}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii", "replace")

        sock = None
        try:
            sock = socket.create_connection(endpoint, timeout=self.connect_timeout)
            if scheme == "https":
                sock = self.tls.wrap_socket(sock, server_hostname=host)
            sock.settimeout(self.connect_timeout)
            sock.sendall(request)
            chunks = bytearray()
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.extend(data)
        except OSError as exc:
            print(f"[-] ATGET failed for {url}: {exc}")
            self.result("NO CARRIER")
            return
        finally:
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass

        raw_resp = bytes(chunks)
        header_end = raw_resp.find(b"\r\n\r\n")
        body = raw_resp[header_end + 4:] if header_end != -1 else raw_resp
        if body:
            self.out(body, payload=True)
        self.result("OK")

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
        if self.profile != "sixfour" and "P" in modifier:
            self.petscii = True
        if "R" in modifier or ("X" not in modifier and self.flow == FCT_RTSCTS):
            flow = FCT_RTSCTS
        elif "X" in modifier:
            flow = FCT_NORMAL
        else:
            flow = FCT_DISABLED
        self.send_info([f"DIALING {host}:{port}..."])
        proxied = self.should_proxy(host, port, modifier, from_phonebook)
        endpoint = self.proxy if proxied else (host, port)
        if proxied:
            self.log_event(f"proxy route {host}:{port} -> {endpoint[0]}:{endpoint[1]}")
        try:
            self.remote = socket.create_connection(endpoint, timeout=self.connect_timeout)
            if "S" in modifier:
                self.remote = self.tls.wrap_socket(self.remote, server_hostname=host)
            self.remote.setblocking(False)
        except (OSError, ValueError) as e:
            print(f"[-] Connection failed to {host}:{port} -> {e}")
            if self.remote:
                self.remote.close()
            self.remote = None
            self.result("NO CARRIER")
            return
        self.proxy_target = (host, port) if proxied else None
        self.proxy_buffer.clear()
        self.proxy_request_sent = False
        use_telnet = not proxied and (self.telnet_mode == "on" or (self.telnet_mode == "auto" and port == 23))
        self.telnet = TelnetFilter() if use_telnet else None
        self.remote_flow = flow
        self.log_event(f"call to {host}:{port} up, data mode")
        self.to_stream()
        print(f"[+] Connected to {host}:{port}" + (" (telnet)" if use_telnet else "")
              + (" (tls)" if "S" in modifier else ""))
        self.update_dcd()
        self.result("CONNECT")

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

    def check_escape(self, now):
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
            delay = self.s_registers.get(10, 0)
            self.carrier_loss_deadline = float("inf") if delay == 255 else now + delay / 10
            self.debug(f"S10 carrier loss: register={delay} pending={len(self.throttle.queue)}")
        if now >= self.carrier_loss_deadline:
            self.debug(f"S10 expired pending={len(self.throttle.queue)}")
            self.hang_up()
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
            data = remote.recv(min(self.read_size, self.rx_buffer - len(self.throttle.queue) - len(self.throttle.wire)))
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
        if self.telnet:
            data, reply = self.telnet.feed(data)
            if reply:
                self.queue_remote(reply)
                if not self.remote:
                    return
        if data:
            if self.petscii and not self.proxy_target:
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
        self.throttle = Throttle(self.baud)
        self.update_dcd()
        self.data_mode = False
        banner = self.session_banner()
        if banner:
            self.send_info(banner)
        while True:
            watch = [server]
            room = self.tx_buffer - len(self.remote_tx)
            if not self.data_mode or room >= 8:
                watch.append(client)
            reading_remote = (self.remote and self.data_mode and self.eof_at is None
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
            if server in readable:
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
            if reading_remote and self.remote and self.data_mode and (pending or self.remote in readable):
                self.remote_data()
            if self.remote and (self.remote_tx or self.proxy_tx):
                self.pump_remote()
            self.flush()
            self.check_carrier_loss(time.monotonic())
            if self.data_mode:
                self.check_escape(time.monotonic())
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
                   help="Telnet negotiation: auto = only for port 23 (default)")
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
                   help="Modem profile (default: generic)")
    p.add_argument("--rx-buffer", type=int, help="Remote-to-machine payload threshold")
    p.add_argument("--tx-buffer", type=int, help="Machine-to-remote queue capacity")
    p.add_argument("--carrier-loss", choices=["eof", "drain"])
    p.add_argument("--drain-idle-timeout", type=float, metavar="SEC",
                   help="Discard pending call data after SEC without payload writes during EOF drain (default off)")
    p.add_argument("--drain-timeout", type=float, help="Maximum wait before scheduling carrier loss")
    p.add_argument("--s10", type=int, help="Enable/override S10 (0–255)")
    p.add_argument("--eol", choices=["cr", "crlf"])
    args = p.parse_args()
    if any(v is not None and v < 8 for v in (args.rx_buffer, args.tx_buffer)):
        p.error("buffer sizes must be at least 8")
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