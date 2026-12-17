# C64 Hayes-Compatible WiFi Modem Emulator Guide

This project, `wifitcpser.py`, emulates a Hayes-compatible WiFi modem over a
TCP connection. It was designed for a Commodore 64 or 128 running a terminal
program, but it can also be used with VICE or another retro-computer serial
bridge by pointing that bridge at the emulator's TCP port.

The emulator handles AT commands locally, opens outgoing TCP connections, and
relays bytes between the retro computer and the remote host. It does not
configure or connect to a real WiFi adapter: WiFi state is represented by
`wifi_list.txt`, the `--ssid` option, and AT commands.

---

## 1. Start the Emulator

Run it from the project directory:

```text
python3 wifitcpser.py
```

The default settings are:

| Option | Default | Description |
| :--- | :--- | :--- |
| `-v` | `25232` | TCP port for the retro computer or bridge |
| `-s` | `1200` | Output pacing in baud (not a real serial baud setting) |
| `--bind` | `127.0.0.1` | Interface on which the emulator listens |
| `--ssid` | none | Start already connected to this simulated SSID |
| `-n` | none | Phonebook file or command-line entry |
| `--timeout` | `5.0` | TCP connection timeout in seconds |
| `--telnet` | `auto` | Telnet handling: `auto` (as the profile does), `on`, or `off` |
| `--verify-tls` | off | Check certificates on `ATDS` calls |
| `--trace` | none | Append raw remote-stream bytes to a file |
| `--log` | off | Print commands, replies, and IP232 control events |
| `--debug-io` | off | Raw I/O, queue sizes and control events (may contain secrets); implies `--log` |
| `--proxy HOST:PORT` | off | Transparent HTTP proxy for ordinary port 80 calls; phonebook and TLS bypass it |
| `--ip232` | on | Enable TCPSER-style IP232 on the serial connection |
| `--no-ip232` | off | Use raw TCP instead of IP232 |
| `--profile NAME` | generic | `generic`: a classic Hayes AT modem, not a card. `zimodem`, `ultimate64`, `sixfour`: that WiFi modem |
| `--listen PORT` | `6400` | sixfour: port for incoming calls, `0` for none |
| `--listen-bind ADDRESS` | `127.0.0.1` | sixfour: address for incoming calls (`0.0.0.0` lets your network call) |
| `--wrong-speed MODE` | off | sixfour: answer `garbage` or stay `silent` until `AT$SB=` sets a speed |
| `--rx-buffer BYTES` | profile | Pause server reads at this threshold (minimum 8) |
| `--tx-buffer BYTES` | profile | Limit queued output to the server (minimum 8) |
| `--carrier-loss MODE` | profile | Start the carrier delay at EOF (eof) or after draining (drain) |
| `--drain-timeout SEC` | off | Limit total drain time while preserving queued bytes |
| `--drain-idle-timeout SEC` | off | Discard unsent call data after a pause in payload writes |
| `--dcd MODE` | profile | DCD `always` on (ultimate64) or during a `call` (the others) |
| `--s10 N` | profile | Set carrier delay in tenths of a second, 0–255 |
| `--eol MODE` | profile | Choose cr or crlf for modem replies |

Examples:

```text
python3 wifitcpser.py
python3 wifitcpser.py --bind 0.0.0.0 -v 25232 -s 2400
python3 wifitcpser.py --ssid HOME --telnet on
python3 wifitcpser.py -n @phonebook.txt -n 99=example.com:6400
python3 wifitcpser.py --trace trace.log
```

Binding with `--bind 127.0.0.1` permits only local connections. Use
`--bind 0.0.0.0` only on a trusted network.

At startup the emulator creates `wifi_list.txt` if it does not exist. A C64-style client receives the emulator banner, WiFi state, IP
address, and `READY` line, for example:

```text
C64-WIFI-MODEM-EMU V1.3.0 (generic)
BAUD: 1200 | WIFI: NOT CONNECTED | IP: 0.0.0.0
READY
```

Multiple TCP clients are not allowed: while one client is connected, another
client receives `BUSY`.

### Modem profiles and overrides

`generic`, the default, is not a card. It emulates a classic Hayes AT modem:
`ATD`, `ATH`, `ATO`, `ATZ`, `+++` with guard times, S registers, and the usual
result codes. Added to that are commands a Hayes modem never had, for the
network: simulated WiFi (`ATW`), secure calls (`ATDS`), a phonebook and
PETSCII messages. The other three profiles copy the firmware of a real WiFi
modem (section 8a).

| Profile | RX threshold | TX queue | Baud | Carrier loss | S10 | EOL |
| --- | ---: | ---: | ---: | --- | --- | --- |
| generic (default) | 8192 | 8192 | 1200 | drain | 14 | CRLF |
| zimodem | 4095 | 4096 | 1200 | drain | disabled | CRLF |
| ultimate64 | 512 | 2048 | 38400 | eof | disabled | CR |
| sixfour | 8192 | 8192 | 300 | drain | disabled | CRLF |


RX and TX values are bytes. Select a profile with `--profile` and override
individual settings as needed. Explicit `--s10` enables S10 on any profile.
The ZiModem profile stops remote reads during XOFF. The other profiles
continue reading until the RX threshold is reached.

Serial and remote relay writes are nonblocking and retain partial writes.
RX is a remote-read threshold, not a hard cap on all output; command responses
and encoded batches can exceed it. TX overflow aborts the call rather than
silently truncating; proxy request staging is separately bounded by the HTTP
header limit. TLS handshake and dialing remain synchronous. TLS readiness
edge cases and full VICE integration require further testing. The commands and
answers of the real cards are in section 8a. Profiles do not emulate physical
UART/ACIA FIFOs or GPIO timing.
IP232 cannot communicate RTS directly. SwiftLink is an interface, not a profile.

```bash
python wifitcpser.py --profile zimodem -s 9600
python wifitcpser.py --profile ultimate64
python wifitcpser.py --profile generic --rx-buffer 16384 --s10 14
```

---

## 2. Output Pacing and Terminal Settings

The `-s` option controls how quickly bytes are sent to the TCP client. It is
used to approximate output at the selected baud:

```text
python3 wifitcpser.py -s 1200
python3 wifitcpser.py -s 2400
python3 wifitcpser.py -s 0
```

`-s 0` disables pacing. This setting is chosen when the emulator starts; AT
baud commands do not change the Python process's output pacing.

Use line-ending and echo settings appropriate for the terminal program:

```text
ATE1
ATR0
ATV1
ATQ0
```

The default settings are echo on, verbose result words, quiet off, and
CRLF line endings.

---

## 3. WiFi Simulation

The WiFi network list comes from `wifi_list.txt`. Each line is:

```text
SSID,RSSI,ENCRYPTED
```

For example:

```text
HOME,-55,*
BBS1,-62,*
PUBLIC,-80,
```

The `*` indicates that a password is required.

| Command | Emulator behavior |
| :--- | :--- |
| `ATW` | Lists the networks in `wifi_list.txt` |
| `ATW"SSID"` | Connects to an open network |
| `ATW"SSID,PASSWORD"` | Connects to an encrypted network, if the password is supplied |
| `ATW0` | Disconnects from the simulated WiFi network |

The emulator does not validate the password. It only refuses an encrypted
network if no password was supplied. The IP address is reported as
`0.0.0.0` while disconnected and otherwise as the host machine's active local
IP address.

Example:

```text
ATW
ATW"HOME,my-password"
ATI3
ATI2
```

Starting the emulator with `--ssid HOME` begins in the connected state. The
WiFi state remains active while the same emulator process remains open and
survives retro-computer client disconnect/reconnect cycles.

---

## 4. Information and Formatting Commands

| Command | Emulator behavior |
| :--- | :--- |
| `AT` | Returns `OK` |
| `A/` | Repeats the last AT command |
| `ATI` or `ATI0` | Shows emulator version, WiFi state, and IP |
| `ATI2` | Shows the local IP address |
| `ATI3` | Shows the simulated connected SSID |
| `ATI6` | Shows a stable pseudo-MAC address |
| `ATE0` / `ATE1` | Disables/enables command-mode echo |
| `ATV0` / `ATV1` | Uses numeric/word result codes |
| `ATQ0` / `ATQ1` | Enables/disables modem result codes |
| `ATR0` | Uses CR for modem-generated output |
| `ATR1` | Uses CRLF for modem-generated output |
| `AT&P0` | Disables PETSCII conversion |
| `AT&P1` | Enables PETSCII conversion of modem messages and call data |
| `ATZ` | Hangs up and resets settings to their defaults |
| `AT&F` | Same reset behavior as `ATZ` |

`ATZ` and `AT&F` do not restore a saved configuration or persistent WiFi state:
this emulator has no flash configuration and keeps the in-memory WiFi state.

Multiple commands may share one line, for example:

```text
ATE0V1Q0
ATR0
```

---

## 5. Result Codes

With `ATV1` (the default), the emulator uses word responses:

| Name | Meaning |
| :--- | :--- |
| `OK` | Command succeeded |
| `CONNECT` | TCP connection established |
| `RING` | Not used by this emulator |
| `NO CARRIER` | WiFi disconnected, host connection failed or active call lost |
| `ERROR` | Unsupported or invalid command |
| `BUSY` | TCP serial client is already occupied |
| `NO ANSWER` | Not used by this emulator |

With `ATV0`, numeric result codes are used instead:

```text
0  = OK
1  = CONNECT
2  = RING
3  = NO CARRIER
4  = ERROR
7  = BUSY
8  = NO ANSWER
```

`ATQ1` suppresses all result codes.

---

## 6. Dialing and the Phonebook

The emulator must be connected to its simulated WiFi network before dialing.

### Phonebook

`phonebook.txt` has one entry per line:

```text
number=host:port
```

For example:

```text
1=bbs.example.org:6400
2=example.org
```

If no port is supplied, port `23` is used. Entries can also be supplied on the
command line:

```text
python3 wifitcpser.py -n 99=example.com:6400
python3 wifitcpser.py -n @/path/to/phonebook.txt
```

Repeating `-n` adds entries. No phonebook is loaded unless `-n` is used.

### Direct Dial

```text
ATD"bbs.example.org:23"
ATD"example.org"
ATDT"bbs.example.org:23"
ATDP"example.org:23"
```

If no port is included, port `23` is assumed. `ATDT` accepts the `T` dial modifier, but Telnet filtering is controlled
by `--telnet` and the destination port. `ATDP` turns PETSCII conversion on, as `AT&P1` does (see section 7).

To dial a phonebook entry:

```text
ATD1
```

A literal numeric host is not accepted unless it matches a phonebook key.

### Telnet Handling

The default `--telnet auto` setting enables Telnet negotiation handling for
port `23`. Use `--telnet on` for every outgoing connection or `--telnet off`
to disable it.

The Telnet filter removes negotiation bytes from the remote stream, replies
to supported Echo/SGA options, and escapes outgoing IAC bytes. It does not
implement Zimodem's full Telnet command set.

### Flow Control

As in Zimodem, XON/XOFF flow control lets a slow machine stop the modem:

| Command | Emulator behavior |
| :--- | :--- |
| `ATF0` | RTS/CTS (accepted; IP232 and raw TCP carry no RTS; VICE pauses socket reads, and TCP backpressure eventually applies) |
| `ATF1` | XON/XOFF |
| `ATF2` / `ATF3` | Zimodem's packet modes (accepted; no effect) |
| `ATF4` | None (the default, also after `ATZ` / `AT&F`) |
| `AT&K0`-`AT&K2` | None |
| `AT&K3` | RTS/CTS |
| `AT&K4` | XON/XOFF |
| `ATDX"host[:port]"` | Dial with XON/XOFF for this call |
| `ATDS"host:port"` | Dial with TLS; certificates are not checked unless `--verify-tls` |
| `ATDR"host[:port]"` | Dial with RTS/CTS for this call |

`ATF5` and above, `AT&K5` and `AT&K6` give `ERROR`, as on Zimodem.

With XON/XOFF on, `$13` (XOFF) from the machine holds everything the modem
sends it, and `$11` (XON) releases it. The modem keeps both bytes and never
passes them on. In PETSCII, `$11` is cursor down and `$13` is HOME, so those
keys can't be sent while XON/XOFF is on. While XOFF holds output, Zimodem stops remote reads immediately; other profiles continue until the configured threshold. Queued bytes normally wait for XON. A local abort or idle timeout releases XOFF and discards unsent call data. TCP backpressure eventually reaches the host; this
is not a guarantee against transport errors or ACIA overruns.

The `ATF` setting applies in command mode. A call has its own, as Zimodem
does it: XON/XOFF only when dialled with `X`, RTS/CTS with `R` or when `ATF0`
is set, otherwise none. So `ATF1` followed by a plain `ATD` gives a call
without flow control. When the call starts, or `ATO` resumes it, its setting
replaces the `ATF` one and output is released.

### Hang Up and Reconnect

| Command | Emulator behavior |
| :--- | :--- |
| `ATH` or `ATH0` | Hangs up the active TCP connection |
| `ATO` | Resumes Stream Mode to the active connection |
| `ATZ` | Hangs up and resets settings |

When a call is active, enter Command Mode with a guarded escape sequence:

```text
pause 1 second
+++
pause 1 second
```

The call remains open. Use `ATO` to return to Stream Mode, or `ATH` to hang
up. `ATH1` and other numbered hangup forms are not implemented.

After the server closes, the serial session stays open. With `AT&C1`,
the modem queues DCD off behind any retained output, followed by
`NO CARRIER` unless quiet mode is active. With `AT&C0`, DCD stays on.

In `eof` mode the carrier delay starts at detected EOF. In `drain` mode
it starts when the output queues empty or a drain timer expires. If S10
is disabled there is no additional delay.

#### Drain timers and cancellation
Both timeout options are disabled by default. They apply only to
`--carrier-loss drain` after the modem detects remote EOF. A full buffer
can delay EOF detection while TCP reads are paused.

- `--drain-timeout SEC` limits total waiting time and preserves queued data.
- `--drain-idle-timeout SEC` discards unsent call data after SEC without a
  successful payload write to the serial socket. Each successful partial
  write restarts the timer. Zero skips the wait. Expiry releases XOFF.
- If both are set, the first observed expiry starts S10. Idle takes priority
  if both expire in the same polling cycle. Neither timer runs during S10.
  An idle limit shorter than the interval between writes can truncate data.

```bash
python wifitcpser.py --profile generic --drain-idle-timeout 10
```

At 1200 baud a 4 KiB response can take about 34 seconds to send. The command
above lets it finish as long as writes continue at intervals under 10 seconds.
Socket acceptance cannot confirm that VICE or the C64 consumed the bytes.

For direct and proxied calls, `ATH`, `ATH0`, DTR loss with `&D2` or `&D3`,
`ATZ` and `AT&F` cancel both directions immediately, including during drain.
The modem retains local replies and DCD events and finishes any IP232 escape
already started. Bytes accepted by the OS cannot be recalled.

---

## 7. PETSCII and Characters

With `AT&P1`, the modem converts everything between the machine and the
remote host, as Zimodem does: modem messages and data from the host go from
ASCII to PETSCII, and bytes typed or sent by the machine go from PETSCII to
ASCII, both in command mode and during a call. The conversions are limited to
the common C64/PETSCII character ranges. Transparent HTTP proxy calls bypass
stream PETSCII conversion in both directions; modem-generated messages still
follow the PETSCII setting.

`ATDP` turns the same conversion on. It stays on after the call, until `AT&P0`,
`ATZ` or `AT&F`.

Use it for a plain PETSCII terminal calling an ASCII host. Leave it off for
PETSCII BBSes and for terminals that translate ASCII themselves: there the
conversion swaps letter case and garbles PETSCII graphics.

Command-mode backspace and the C64 `INST/DEL` key clear the last command
buffer byte. Echo is handled locally in command mode.

---

## 8. Command Reference Supported by This Emulator

| Command | Supported behavior |
| :--- | :--- |
| `AT` | `OK` |
| `A/` | Repeat the last AT command |
| `+++` | Guarded escape from Stream Mode |
| `ATI` / `ATI0` | Version and status |
| `ATI2` | Local IP |
| `ATI3` | Connected SSID |
| `ATI6` | Pseudo-MAC address |
| `ATW` | List simulated networks |
| `ATW"SSID,PASSWORD"` | Connect to a simulated network |
| `ATW0` | Disconnect WiFi |
| `ATD` | Dial a host, port, or phonebook entry |
| `ATDT` | Dial (Telnet handling depends on `--telnet`) |
| `ATDP` | Dial with PETSCII conversion on (like `AT&P1`) |
| `ATDX` / `ATDR` | Dial with XON/XOFF / RTS/CTS for this call |
| `ATO` | Return to the active connection |
| `ATH` / `ATH0` | Hang up |
| `ATE0` / `ATE1` | Echo off/on |
| `ATV0` / `ATV1` | Numeric/verbose results |
| `ATQ0` / `ATQ1` | Results on/off |
| `ATR0` / `ATR1` | CR / CRLF modem output |
| `AT&P0` / `AT&P1` | PETSCII conversion off/on |
| `ATF0`-`ATF4` | Flow control: RTS/CTS, XON/XOFF, packet modes, none |
| `AT&K0`-`AT&K4` | Flow control: none, RTS/CTS (3), XON/XOFF (4) |
| `ATZ` / `AT&F` | Hang up and reset defaults |
| `AT&D0`-`AT&D3` | DTR handling (see IP232 section) |
| `AT&C0` / `AT&C1` | Forced carrier / actual carrier |
| `ATSn?` / `ATSn=v` | Read / set supported S-registers |

The following common modem commands are deliberately accepted and ignored:

```text
ATB, ATC, ATL, ATM, ATN, ATX, ATY,
AT&S, AT&W
```

This makes common terminal initialization strings less likely to report
`ERROR`, but it does not implement their real hardware behavior.

Important unsupported commands include real baud reconfiguration (`ATB`),
server listeners (`ATA` / `ATN`), connection IDs (`ATC`), RTS/CTS
handshake pins and their registers, packet commands (`ATT` / `ATL`), persistent flash
settings (`AT&W` / `AT&L`), firmware updates (`AT&U`), and NTP or printer
commands.

### S-registers

| Register | Default | Behavior |
| :--- | :--- | :--- |
| S0 | 0 | Stored; auto-answer is not implemented |
| S1 | 0 | Stored; incoming ring counting is not implemented |
| S2 | 43 | Escape character (`+`) |
| S10 | 14 for generic, otherwise disabled unless overridden | Carrier-loss delay in 100 ms units; 0 immediate, 255 indefinite |
| S12 | 50 | Escape guard time in 20 ms units (1 second by default) |

Use `ATSn=v` to set a supported register and `ATSn?` to query it.
`ATSn` selects a register; `ATS?` queries the last selected register.
Successful register operations do not emit a separate `OK` in this version.
`ATZ` and `AT&F` reset S10 to its configured default (14 for generic); the other listed stored registers are retained.

---

## 8a. The real cards

Sections 3 to 8 describe `generic`, which is a classic Hayes AT modem and not a
card. The other profiles
answer as the source of their firmware does. Commands that are not listed here
give what the firmware gives for an unknown one.

A real card is switched on with the computer, so it says what it says at
power-on only once, when the emulator's first serial client connects; later
clients find it already on.

### zimodem: Zimodem 4.0.3 on an ESP8266

Source: [bozimmerman/Zimodem](https://github.com/bozimmerman/Zimodem). The
differences from `generic`:

| | Zimodem |
| --- | --- |
| Answers | No empty line before them: `OK` and a line end |
| `ATDT`, `ATDP`... | The letters of `,EXPRTS+` right after `ATD` are always modifiers, so quote the host: `ATDTretro.example.org` dials `o.example.org` |
| Telnet | Only when dialled with `T`, on any port, and unless `S62=0`. Options are refused, except the terminal type |
| Call up | `CONNECT` and the connection's number, counted from 1; with `S41=1` the speed |
| Dial failed, or no Wi-Fi | `NO ANSWER` |
| `+++` | 0.9 s of silence on both sides; the host gets it too. In command mode it hangs up |
| Data during a call in command mode | Shown in packets: `[ number length checksum ]` |
| `ATO` | `OK` (`CONNECT` with `S0=0`); without a call `ERROR` |
| `ATH0` without a call | `ERROR` (`ATH` is `OK`) |
| `ATW`, `ATW0`, `ATWn` | List the networks: `HOME (-55)*` |
| `ATW"SSID,PASSWORD"` | `OK` or `ERROR`, no messages. `AT$SSID=`, `AT$PASS=` and `ATC` do the same |
| `AT&W`, `AT&L`, `AT&F` | Save, load, forget the settings (kept until the emulator ends) |
| `AT&D`, `AT&C` | Packet delimiters; `ERROR`. DTR is ignored, unless `S63=2` |
| `ATBn` | Sets the speed (the output pacing) |
| `ATP` | Phonebook: list, `ATP"5=host:port,note"`, `ATP"5=DELETE"` |
| `ATI0`-`ATI6`, `ATI9` | Banner, settings, IP, SSID, version, all settings, MAC, SSID |
| A line without `AT` | No answer |

Not simulated (they give `ERROR`): more than one connection, packet
connections and commands (`ATC`, `ATT`, `ATL`), listeners (`ATA` with a port),
`AT&G`, `AT&H`, `AT&O`, `AT&T`, `AT&U`, `AT&Y`, `AT+` commands, `ATI7`, `ATI8`.

### ultimate64: Ultimate 64 and Ultimate-II

Source: [GideonZ/1541ultimate](https://github.com/GideonZ/1541ultimate),
`software/io/acia/modem.cc`.

- Commands: `A D E H I M O S V Z ? =` and nothing else. No spaces between them.
  One answer for the line, the last command's. What comes before `AT` is skipped.
- Answers are `CR text CR`, or the number with `ATV0`. `ATI` answers only its text.
- `ATDT host:port`: the default port is **80**; no quotes. `CONNECT`;
  `NO ANSWER` if the name is unknown, `NO CARRIER` if the host doesn't answer.
- A call that ends, for any reason, gives `NO CARRIER`: after `ATH`, `OK` and
  `NO CARRIER`. `ATZ` hangs up and resets the registers.
- `+++` needs no silence before it, S12 after it, and the host gets it too.
  Data goes on arriving in command mode.
- Registers S0-S15. `ATS?` answers the value without `OK`.
- DTR off hangs up and forgets a half-typed command.
- DCD is always on, the Ultimate's default setting; `--dcd call` is its
  "Active when connected".

Not simulated: incoming calls (port 3000).

### sixfour: WiFi SIXFOUR, build 20160621182048

Source: [RolandJuno/esp8266_modem](https://github.com/RolandJuno/esp8266_modem).
Later forks differ. One command per line.

| Command | Effect |
| --- | --- |
| `AT?` | Help; `PRESS SPACE` waits for a space |
| `ATI` | Wi-Fi and call status |
| `ATDThost:port` | Dial (port 23 if none, no quotes); failed: `NO ANSWER` |
| `ATDSn`, `AT&Zn=host:port`, `AT&Zn?` | Dial, set, show speed dial 0-9 (`-n 0=host:port` sets one, too) |
| `ATH` | Hang up; always `NO CARRIER (hh:mm:ss)` |
| `ATO` | Back to the call, or `ERROR` |
| `ATA` | Answer the call that rings (`ERROR` if none does) |
| `ATS0=0`, `ATS0=1`, `ATS0?` | Auto-answer off, on (the default), show |
| `AT$BM=text`, `AT$BM?` | Message for callers who can't get through |
| `AT$SSID=`, `AT$PASS=`, `ATC1`, `ATC0` | Wi-Fi name and password, join, leave. Without a password it doesn't join |
| `ATGEThttp://host/path` | Sends the request; the answer, headers included, is a call. No https |
| `ATNET0`, `ATNET1`, `ATNET?` | Telnet off (the default), on, show |
| `AT$SB=n`, `AT$SB?` | Speed: 300, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200 |
| `ATE`, `ATV`, `AT&K`, `AT&P` with `0`, `1`, `?` | Echo, words, RTS/CTS, pin polarity (`AT&K2` is accepted and does nothing) |
| `ATPET=0/1/?`, `ATHEX=0/1` | Drop bit 7; echo in hexadecimal |
| `AT&V`, `AT&W`, `ATZ`, `AT&F` | Show, save, reload, forget the settings. None of them hangs up |
| `AT$SP=n`, `AT$RB`, `ATIP?` | Port for calls (after `AT&W` and a restart), restart, address |

**Power-on.** The card says nothing until it gets a RETURN; what came before it
is lost. Then its banner, the attempt to join the Wi-Fi (`--ssid`, or the saved
one) and `OK`.

**Calls.** `+++` needs no silence before it, a second after it, and the host
gets it too. When the host hangs up, `NO CARRIER` comes at once after the last
data; in command mode the card notices only after `ATO`. DTR does nothing: the
card doesn't have it.

**Incoming calls.** While on the Wi-Fi the card listens on port 6400 of this
computer (`telnet 127.0.0.1 6400`). With auto-answer it says `RING address`
and, a second later, `CONNECT 9600`. Without, it says `RING` every 6 seconds;
after four the caller gets the busy message. So does anyone who calls during a
call, and the machine sees nothing of that.

**Speed.** `AT$SB=` with a new speed says `SWITCHING SERIAL PORT TO n IN 5
SECONDS`, takes nothing for 5 seconds, then says `OK`. It also sets the output
pacing, except with `-s 0`. A TCP line has no speed, so `--wrong-speed` stands
in for a card that is set to another one than the machine: whatever it gets, it
answers unprintable bytes (`garbage`) or nothing (`silent`). Only `AT$SB=` gets
through, with any valid speed, and ends it.

Not simulated: the card's web page. Settings are kept until the emulator ends.

## 9. Diagnostics

Use `--trace` to capture bytes received from the remote host:

```text
python3 wifitcpser.py --trace trace.log
```

Use `--log` to print the conversation with the machine, a line at a time,
with the seconds since start:

```text
    2.575 MC>  ATDT"example.com:80"\r
    2.575 <MOD ATDT"example.com:80"
    2.578 ---- call to example.com:80 up, data mode
    2.578 <MOD \r\nCONNECT\r\n
    3.877 ---- the remote host closed the call
    3.877 ---- hang up, 2671 bytes still queued for the machine
    3.877 <MOD \r\nNO CARRIER\r\n
```

* `MC>` what the machine sends in Command Mode (data sent during a call is
  not shown; `--trace` has what the host sends)
* `<MOD` the modem's own output: echo, result codes, messages
* `----` calls, hang-ups and escapes, with the bytes of the call still
  waiting in the Python payload queue (held by XOFF or not paced out yet; RTS is not directly observable)

The emulator also prints status information to the terminal:

* TCP clients accepted/rejected
* Dial host and port
* Telnet mode
* AT commands
* Connection and hang-up events
* Escapes to Command Mode
* TCP session errors

---

## 10. IP232 Serial Transport (VICE / TCPSER)

Since V1.1.5, IP232 is enabled by default on the retro-computer TCP port.
It carries serial bytes and modem control signals over the same connection.
It does not change the outgoing remote TCP, Telnet or TLS protocol.

### Configuration

```text
python3 wifitcpser.py -v 25232 -s 9600 --ssid HOME --log
```

In VICE, select the appropriate RS-232 device, set its network address to
`127.0.0.1:25232`, and enable IP232 for that device. VICE is the TCP client;
the emulator is the server. For example, for RS-232 device 1:

```text
-rsdev1 127.0.0.1:25232 -rsdev1ip232
```

For a raw TCP client, disable IP232 on both ends:

```text
python3 wifitcpser.py --no-ip232 -v 25232 -s 9600 --ssid HOME
```

### Wire protocol

| Hex bytes | Machine to modem | Modem to machine |
| :--- | :--- | :--- |
| `FF 00` | DTR OFF | DCD OFF |
| `FF 01` | DTR ON | DCD ON |
| `FF FF` | Literal FF | Literal FF |
| `00`–`FE` | Serial data | Serial data |

Unknown escape sequences are ignored. IP232 does not carry RTS/CTS or
baud-rate configuration. Output pacing counts serial bytes before escaping;
DCD messages do not consume the baud pacing budget, but are queued behind
preceding payload and respect XON/XOFF holds. Literal FF data is escaped;
control events are sent raw. VICE also recognizes `FF 02` (RI on, DCD off)
and `FF 03` (RI and DCD on), but this emulator does not generate RI.

### Hayes modem control

| Command | Behavior |
| :--- | :--- |
| `AT&D0` | Ignore DTR changes |
| `AT&D1` | On falling DTR, enter command mode if streaming; keep the call |
| `AT&D2` | On falling DTR, hang up (default) |
| `AT&D3` | On falling DTR, hang up and reset modem settings |
| `AT&C0` | Force DCD ON |
| `AT&C1` | DCD follows the remote connection (default) |

DTR starts OFF for each serial session. Only an ON-to-OFF transition triggers
the configured DTR action. Initial DCD is sent when the client connects,
and subsequent changes are queued when carrier state changes. A DTR-triggered
hangup of an active call reports `NO CARRIER` unless quiet mode suppresses it.
The guarded `+++` escape does not drop carrier. In raw TCP mode, no DTR/DCD
messages are exchanged.

### TCP fragmentation and binary data

TCP does not preserve message boundaries. The IP232 decoder retains its
`escaped` state between `recv()` calls and resets it only for a new session.
For example:

| TCP read | Decoded event | Pending escape |
| :--- | :--- | :--- |
| `41 42 FF` | Data: `41 42` | yes |
| `01 43 FF` | DTR ON, then data: `43` | yes |
| `FF 44` | Data: `FF 44` | no |

Data and control events are processed in wire order. Outgoing literal FF
bytes are doubled, including binary call data. For binary transfers, disable
PETSCII conversion and software flow control when appropriate. IP232 escaping
is independent of Telnet IAC escaping on the remote side.

With `--log`, IP232 DTR and DCD events appear alongside modem diagnostics.
This describes the implemented protocol subset, not full TCPSER or Zimodem
compatibility. Incoming modem calls are not implemented.

### RTS, buffering and diagnostics

VICE pauses ACIA receive polling when RTS is inactive, after any outstanding
receive event. IP232 DCD/RI updates are parsed in that same receive path;
status polling alone returns cached state. CTS/DSR are synthesized by VICE.
The ACIA receive register holds one byte; leaving RTS active without servicing
it can cause overrun. The Python remote-read threshold is profile dependent; OS TCP buffers are separate. Relay writes retain partial writes without blocking.

With `--debug-io`, look for `TCP RX PAUSED` and `TCP RX RESUMED` to
diagnose backpressure. After `TCP EOF`, check for `DRAIN COMPLETE`,
`DRAIN TIMEOUT` (data retained) or `DRAIN IDLE TIMEOUT` (data discarded).
`HANGUP reason=` identifies a local abort. The `SERIAL TX` and
`IP232 CONTROL TX` messages appear when bytes enter the wire buffer,
before socket delivery. Logs may contain credentials and private data.

See [IP232 analysis](IP232_ANALYSIS.md) for queue ordering, log interpretation
and regression tests.
