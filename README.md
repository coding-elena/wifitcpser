# C64 WiFi TCP Serial Emulator

`wifitcpser.py` is a Python TCP modem emulator for Commodore 64 and
Commodore 128 terminal programs. It emulates the serial-facing behavior of a
C64 WiFi modem card based on ESP8266/ESP01-style Zimodem firmware, while
keeping the complete emulation inside a host process.

It provides a useful subset of Hayes/Zimodem-compatible AT commands for
outgoing TCP connections and is intended primarily for testing terminal
software and BBS workflows under VICE or another retro-computer serial
bridge.

This is not firmware for a physical ESP8266/ESP01 device. It does not scan or
configure real access points, flash firmware, save persistent settings, or
implement Zimodem listeners and connection IDs. WiFi and phonebook data are
simulated by local files and command-line options.

## How It Works

The retro computer connects to this process through a TCP serial bridge. VICE
or another bridge presents that TCP connection as a serial/RS-232 device to
the C64 or C128.

```text
C64/C128 terminal
        |
        | serial/RS-232
        |
VICE or serial bridge <--> TCP 127.0.0.1:25232 <--> wifitcpser.py
                                                           |
                                                           | TCP
                                                           v
                                                     Remote BBS/server
```

The emulator:

- accepts one retro-computer TCP client;
- handles AT commands locally;
- maintains simulated WiFi state;
- opens outgoing TCP connections;
- relays bytes in both directions and preserves output ordering between payload and IP232 carrier events;
- optionally filters Telnet negotiation;
- optionally converts modem output and command input between ASCII and PETSCII.

A second client is rejected with `BUSY`.

## Requirements

- Python 3
- A terminal program or VICE serial/RS-232 bridge
- Network access to the hosts you want to dial

The project has no third-party Python dependencies.

## Quick Start

Start the emulator on the default local address and port:

```bash
python3 wifitcpser.py
```

The defaults are:

| Setting | Default |
| --- | --- |
| Listen address | `127.0.0.1` |
| Listen port | `25232` |
| Serial transport | IP232 |
| Output pace | `1200` baud |
| WiFi state | disconnected |
| Telnet handling | automatic for port 23 |
| Phonebook | no entries are loaded automatically |

In VICE or your serial bridge, connect to:

```text
127.0.0.1:25232
```

On startup the TCP client receives a banner similar to:

```text
C64-WIFI-MODEM-EMU V1.2.0 (generic)
BAUD: 1200 | WIFI: NOT CONNECTED | IP: 0.0.0.0
READY
```

The emulator creates `wifi_list.txt` when it does not already exist. It does
not create or load a phonebook unless one is supplied with `-n`.

## Command-Line Options

| Option | Default | Description |
| --- | --- | --- |
| `-v PORT` | `25232` | TCP port for the retro-computer client |
| `-s BAUD` | `1200` | Approximate outgoing byte rate; `0` disables pacing |
| `--bind ADDRESS` | `127.0.0.1` | Interface to listen on |
| `--ssid SSID` | none | Start connected to a simulated WiFi network |
| `-n SOURCE` | none | Repeatable phonebook file or inline entry |
| `--timeout SEC` | `5.0` | Outgoing TCP connection timeout |
| `--ip232` / `--no-ip232` | IP232 enabled | Select IP232 or raw TCP on the serial side |
| `--telnet MODE` | `auto` | `auto`, `on`, or `off` |
| `--proxy HOST:PORT` | off | Transparent HTTP proxy for ordinary port 80 calls (proxy-capable versions) |
| `--verify-tls` | off | Check certificates on `ATDS` calls (Zimodem does not) |
| `--trace FILE` | none | Append received remote-stream bytes to a file |
| `--log` | off | Print the machine's commands and the modem's replies |
| `--debug-io` | off | Log raw I/O, queue sizes and IP232 events; may expose secrets |

Examples:

```bash
python3 wifitcpser.py
python3 wifitcpser.py --bind 0.0.0.0 -v 25232 -s 2400
python3 wifitcpser.py --ssid HOME
python3 wifitcpser.py -n @phonebook.txt -n 99=example.com:6400
python3 wifitcpser.py --telnet on --trace trace.log
```

Binding to `0.0.0.0` exposes the emulator to the network. Use it only on a
trusted network.

The `-s` value approximates serial output at the selected baud using
`baud / 10` bytes per second. It does not change a real serial baud rate and
cannot configure VICE or your terminal program.

## Simulated WiFi

WiFi networks are read from `wifi_list.txt` when the emulator starts:

```text
SSID,RSSI,ENCRYPTED
```

The included file contains:

```text
HOME,-55,*
BBS1,-62,*
PUBLIC,-80,
```

A final `*` marks an encrypted network. The password is required syntactically
but is not validated.

```text
ATW
ATW"HOME,my-password"
ATW"PUBLIC"
ATI3
ATI2
ATW0
```

The emulator reports `0.0.0.0` while disconnected and the host machine's active
local IP address while connected. WiFi state remains active across
retro-computer client disconnect/reconnect cycles within the same emulator
process.

## Phonebook

Phonebook entries use this format:

```text
number=host:port
```

The project includes [phonebook.txt](phonebook.txt) as an example collection of
C64 BBS addresses:

```text
1=13th.hoyvision.com:6400
2=64vintageremixbbs.dyndns.org:6400
```

The phonebook list is sourced from [C64 BBS List](https://www.c64bbslist.com/)
and is provided for convenience. BBS availability and addresses may change.

Load a file by prefixing it with `@`, or supply entries directly:

```bash
python3 wifitcpser.py -n @phonebook.txt
python3 wifitcpser.py -n 99=example.com:6400
python3 wifitcpser.py -n @phonebook.txt -n 99=example.com:6400
```

Dial a listed number or a direct address:

```text
ATD1
ATD"bbs.example.org:6400"
ATD"example.org"
```

If no port is supplied, port `23` is used.

## Supported AT Commands

Commands are case-insensitive. E, V, Q, R, and &P values may be combined on one
line, for example `ATE0V1Q0R0`.

| Command | Behavior |
| --- | --- |
| `AT` | Return `OK` |
| `A/` | Repeat the last AT command |
| `+++` | Enter Command Mode after the guarded one-second escape sequence |
| `ATI0` | Show version, WiFi state, and IP |
| `ATI2` | Show the local IP address |
| `ATI3` | Show the simulated SSID |
| `ATI6` | Show a stable pseudo-MAC address |
| `ATW` | List networks from `wifi_list.txt` |
| `ATW"SSID,PASSWORD"` | Join an encrypted or open network |
| `ATW"SSID"` | Join an open network |
| `ATW0` | Disconnect simulated WiFi |
| `ATDnumber` | Dial a phonebook entry |
| `ATD"host[:port]"` | Dial a host and optional port |
| `ATDT"host[:port]"` | Dial with T modifier; Telnet handling follows `--telnet` |
| `ATDP"host[:port]"` | Dial and enable PETSCII output conversion |
| `ATDX"host[:port]"` | Dial with XON/XOFF flow control for this call |
| `ATDS"host:port"` | Dial with TLS (e.g. port 443); certificates are not checked unless `--verify-tls` |
| `ATO` | Resume the open TCP connection in Stream Mode |
| `ATH` / `ATH0` | Hang up |
| `ATE0` / `ATE1` | Disable/enable command-mode echo |
| `ATV0` / `ATV1` | Use numeric/verbose result codes |
| `ATQ0` / `ATQ1` | Enable/suppress result codes |
| `ATR0` | Use CR for modem-generated output |
| `ATR1` | Use CRLF for modem-generated output |
| `ATF1` / `AT&K4` | XON/XOFF flow control (`ATF4` / `AT&K0`: none) |
| `AT&P0` | Disable PETSCII conversion |
| `AT&P1` | Enable PETSCII conversion |
| `AT&C0` / `AT&C1` | Force DCD on / follow carrier (default) |
| `AT&D0`–`AT&D3` | Ignore DTR / command mode / hang up (default) / hang up and reset |
| `ATZ` / `AT&F` | Hang up and reset in-memory settings |
| `ATSn?` / `ATSn=v` | Query/set supported registers S0, S1, S2, S10, S12 |
| `ATS10=14` | Carrier-loss delay: 14 × 100 ms (default); 0 immediate, 255 indefinite |

`ATZ` and `AT&F` do not reload a saved card configuration. The emulator has no
flash storage. WiFi state remains in process memory.

### Result Codes

| Value | Numeric | Verbose |
| --- | ---: | --- |
| OK | `0` | `OK` |
| CONNECT | `1` | `CONNECT` |
| RING | `2` | `RING` |
| NO CARRIER | `3` | `NO CARRIER` |
| ERROR | `4` | `ERROR` |
| BUSY | `7` | `BUSY` |
| NO ANSWER | `8` | `NO ANSWER` |

Use `ATV0` for numeric codes or `ATV1` for words. `ATQ1` suppresses them.
The emulator never generates `RING` or `NO ANSWER`.

## PETSCII and Output Pacing

`AT&P1` converts the emulator's ASCII modem messages and remote data into C64
character values, as Zimodem does; `AT&P0` turns it off, and so do `ATZ` and
`AT&F`. It is for a plain PETSCII terminal calling an ASCII host; leave it off
for PETSCII BBSes and for terminals that translate ASCII themselves.

```text
AT&P1
AT&P0
```

For a typical C64 setup:

```text
ATE1
ATR0
ATV1
ATQ0
AT&P1
```

`ATR0` makes modem-generated output use CR. `ATR1` uses CRLF. These settings
only affect emulator-generated responses, not data forwarded unchanged from
the remote host.

`-s 0` disables pacing. `-s 1200` and `-s 2400` approximate those output rates
for VICE testing. The actual TCP transport is not a baud-constrained serial
link.

## Dialing and Stream Mode

The emulator must be connected to WiFi before dialing:

```text
ATW"PUBLIC"
ATD"example.com:6400"
```

On success it sends `CONNECT` and enters Stream Mode. Bytes received from VICE
are forwarded to the remote socket; remote bytes are sent back to VICE.

To leave Stream Mode without closing the connection:

1. Wait at least one second with no transmitted data.
2. Send `+++`.
3. Wait at least one second.

The connection remains open:

```text
ATO
ATH
```

`ATO` resumes the connection. `ATH` or `ATH0` closes it.

## Telnet Handling

With `--telnet auto`, Telnet negotiation is enabled only for port `23`.
Use `--telnet on` for every connection or `--telnet off` to pass Telnet bytes
through.

When enabled, the emulator:

- removes Telnet IAC control sequences from received data;
- negotiates Echo and Suppress Go Ahead;
- escapes `IAC` bytes sent to the remote host.

Use `--trace FILE` to append raw remote bytes before Telnet filtering. This is
mainly useful for debugging terminal, VICE, or BBS protocol behavior.

Use `--log` to see the conversation with the machine: what it sends in
command mode (`MC>`), the modem's own replies, echo included (`<MOD`), and
the mode changes (`----`), with the seconds since start.

## VICE Setup

Run the emulator, then configure VICE's RS232 or serial/terminal bridge to
connect to `127.0.0.1:25232`.

For local testing:

```text
Host: 127.0.0.1
Port: 25232
```

Configure the C64 terminal and VICE baud settings consistently with the test
scenario. The emulator's `-s` option paces TCP output independently; it does
not program VICE.

In the terminal program, use CR-only modem output when appropriate, and load
an initialization string such as:

```text
ATE1V1Q0R0
```

On a C64 that requires PETSCII conversion, send `AT&P1`.

## IP232 and raw TCP

IP232 is enabled by default. Enable IP232 in VICE for the selected RS232
network device. For device 1, use `-rsdev1 "127.0.0.1:25232" -rsdev1ip232`.
For raw TCP, start the modem with `--no-ip232` and disable IP232 in VICE.

| Wire bytes | VICE to modem | Modem to VICE |
| --- | --- | --- |
| `FF 00` | DTR off | DCD off |
| `FF 01` | DTR on | DCD on |
| `FF FF` | Literal FF | Literal FF |

The decoder preserves escape state across TCP reads. IP232 applies only to
 the serial-facing connection, independently of remote Telnet or TLS.
DCD changes are queued in wire order with serial payload. At detected remote EOF,
the selected carrier-loss policy determines when S10 starts. On expiry, with `AT&C1`, the modem queues DCD
OFF behind pending payload, then `NO CARRIER` (unless quiet mode is enabled).
The VICE socket stays open. XOFF holds both payload and control events.
VICE does not receive RTS over IP232; its ACIA pauses socket reads when RTS is
inactive, so TCP buffers may fill and DCD/RI updates may remain unread.
The modem implements DTR/DCD only; RI and incoming calls are not implemented.
The remote-read threshold depends on the selected profile. Relay writes are nonblocking.
See [IP232 analysis](doc/IP232_ANALYSIS.md) for details.

For a direct raw TCP VT100 client of the modem, use:

```bash
python3 wifitcpser.py --no-ip232 --ssid HOME
socat STDIO,raw,echo=0,escape=0x1d TCP:127.0.0.1:25232,nodelay
```

For socat directly connected to VICE (without this modem), use
`TCP-LISTEN:25232,reuseaddr` instead of `TCP:127.0.0.1:25232,nodelay`
and disable IP232 in VICE.

## Transparent HTTP Proxy (TimeBackProxy)

Project: [TimeBackProxy](https://github.com/coding-elena/timebackproxy).

With a version of wifitcpser supporting `--proxy HOST:PORT`, HTTP proxying
is transparent to the retro browser or client. No browser proxy configuration
is required. The client dials the original hostname on port 80 as usual;
wifitcpser connects to the configured proxy instead and converts ordinary HTTP
requests to proxy format using the original destination.

```text
C64/C128 browser <-> VICE <-> wifitcpser <-> TimeBackProxy <-> Archive
                     IP232          HTTP           HTTPS
```

### Browse the historical web

Start TimeBackProxy in one terminal (default port 8888):

```bash
python3 timebackproxy.py --date 1996 --info --textmode
```

Start the proxy-capable modem in another terminal:

```bash
python3 wifitcpser.py --ssid HOME --proxy 127.0.0.1:8888
```

Configure VICE to connect to `127.0.0.1:25232` with IP232 enabled.
Open an original HTTP URL in the retro browser, for example:

- `http://www.altavista.com/`
- `http://www.yahoo.com/`
- `http://www.geocities.com/SiliconValley/`

The browser continues to dial the original website, not the proxy address.
For example, it can dial `ATD"www.altavista.com:80"` and send its usual
`GET / HTTP/1.0` request. wifitcpser handles the redirection and request
conversion automatically. Phonebook calls and TLS calls bypass the proxy;
ordinary calls to ports other than 80 are not redirected.

TimeBackProxy retrieves archived pages from Wayback Machine or OoCities, not
from the live web. `--info` displays the actual capture date and `--textmode`
simplifies HTML for older browsers. Capture availability may vary.

To change the requested archive date, open `http://snapshot/1997` directly
in the retro browser. TimeBackProxy handles this internal address without an
external DNS lookup.

The proxy operates on the remote side, independently of IP232. Keep IP232
enabled for VICE, or use `--no-ip232` for a raw TCP serial-side client.
Keep the proxy on a trusted network; the client-to-proxy HTTP link is not
encrypted.

## Unsupported Zimodem Features

This emulator implements a practical testing subset, not the full Zimodem
firmware. It does not implement real hardware or all ESP8266/ESP01 modem
behavior, including:

| Feature | Status |
| --- | --- |
| Real WiFi scan/configuration and password validation | simulated only |
| Persistent flash settings and firmware updates | unsupported |
| Serial baud, data/parity/stop-bit configuration | unsupported; use `-s` |
| RTS/CTS flow control | accepted (`ATF0`, `AT&K3`, `ATDR`); RTS is not transported; VICE pauses socket reads and TCP backpressure eventually applies |
| Incoming TCP listeners and auto-answer | unsupported |
| Multiple connection IDs and background connections | unsupported |
| Runtime phonebook editing with `ATP` | unsupported; use `-n` |
| Packet transmission/retransmission (`ATT`, `ATL`) | unsupported |
| NTP, HTTP file streaming, and hostname/Telnet terminal-type settings | unsupported |
| Packet mask/delimiter or hardware state-machine configuration | unsupported |
| Hardware GPIO/control-pin register settings | unsupported |

For compatibility with common terminal initialization strings, the following
command prefixes are recognized and ignored:

```text
ATB ATC ATL ATM ATN ATX ATY
AT&S AT&W
```

Ignoring these commands does not implement their Zimodem behavior. They are
accepted mainly so a terminal can continue initialization and reveal which
features require work in the emulator.

## Tests

Run the Telnet, IP232, flow-control and TLS regression tests:

```bash
python3 -m unittest test_wifitcpser test_flowcontrol test_tls test_ip232_order test_profiles
```

The emulator can also be exercised with a local HTTP server:

```bash
python3 -m http.server 8000
python3 wifitcpser.py -n 1=127.0.0.1:8000
```

For a live relay test, connect VICE or a TCP client to port `25232`, join
WiFi, and dial:

```text
ATW"PUBLIC"
ATD1
```

## Documentation

- [Comprehensive emulator manual](doc/manual.md)
- [Physical C64/Zimodem modem guide](doc/c64_hayes_compatible_wifi_modem_guide.md)
- [IP232 technical analysis](doc/IP232_ANALYSIS.md)

## Modem profiles and overrides

| Profile | RX threshold | TX queue | Baud | Carrier loss | S10 | EOL |
| --- | ---: | ---: | ---: | --- | --- | --- |
| generic (default) | 8192 | 8192 | 1200 | drain | 14 | CRLF |
| zimodem | 4095 | 4096 | 1200 | drain | unsupported | CRLF |
| ultimate64 | 512 | 2048 | 38400 | eof | unsupported | CR |

Use `--profile generic`, `--profile zimodem` or `--profile ultimate64`.
Overrides: `--rx-buffer BYTES`, `--tx-buffer BYTES` (minimum 8), `-s BAUD`,
`--carrier-loss eof|drain`, `--drain-timeout SEC`, `--s10 0..255`, and
`--eol cr|crlf`. Explicit S10 enables the register on any profile. Reset restores
configured S10 and EOL. Drain waits for the Python payload/control/wire queues,
not the C64. EOF schedules loss immediately, subject to S10; both policies
preserve wire ordering. Drain timeout schedules loss without discarding queued
payload; it does not guarantee delivery by the deadline. S10=255 waits indefinitely.
Zimodem stops remote reads during XOFF; other profiles buffer until threshold.

Serial and remote relay writes are nonblocking and retain partial writes.
RX is a remote-read threshold, not a hard cap on all output; command responses
and encoded batches can exceed it. TX overflow aborts the call rather than
silently truncating; proxy request staging is separately bounded by the HTTP
header limit. TLS handshake and dialing remain synchronous. TLS readiness
edge cases and full VICE integration require further testing. Profiles share
Hayes commands and do not emulate physical UART/ACIA FIFOs or GPIO timing.
IP232 cannot communicate RTS directly. SwiftLink is an interface, not a profile.

```bash
python wifitcpser.py --profile zimodem -s 9600
python wifitcpser.py --profile ultimate64
python wifitcpser.py --profile generic --rx-buffer 16384 --s10 14
python -m unittest -v test_profiles test_ip232_order
```
