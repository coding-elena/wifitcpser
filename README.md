# C64 WiFi TCP Serial Emulator

`wifitcpser.py` is a Python TCP modem emulator for Commodore 64 and Commodore
128 terminal software. It presents a Hayes-compatible AT command interface,
opens outgoing TCP connections, and relays data to and from retro-computer
terminal programs or serial bridges such as VICE.

The emulator supplies a simulated WiFi state and a file-based phonebook. It
does not configure a physical WiFi modem or ESP8266/ESP01 device.

## Features

- Hayes-style AT command handling
- Outgoing TCP dialing with automatic Telnet negotiation
- Seven-digit phonebook entries
- PETSCII command-mode input and output
- Configurable output pacing for 1200, 2400, or higher baud approximations
- Simulated WiFi network list and SSID state
- Guarded `+++` escape sequence for returning to Command Mode
- Optional remote-stream tracing
- Compatible with VICE or other retro-computer TCP serial bridges

## Requirements

- Python 3
- Network access to any BBS or server you intend to dial

There are no third-party Python packages to install.

## Quick Start

Run the emulator from the project directory:

```bash
python3 wifitcpser.py
```

By default it listens on `127.0.0.1:25232` at an output pace of 1200 baud.
Configure your terminal bridge or emulator to connect to that address and port.

To listen on all interfaces:

```bash
python3 wifitcpser.py --bind 0.0.0.0 -v 25232
```

Only expose it to all interfaces on a trusted network.

## Command-Line Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `-v` | `25232` | TCP port for the retro-computer client |
| `-s` | `1200` | Output pacing in baud; use `0` for unlimited pacing |
| `--bind` | `127.0.0.1` | Interface on which to listen |
| `--ssid` | None | Start connected to a simulated WiFi SSID |
| `-n` | `phonebook.txt` | Repeatable phonebook file or inline entry |
| `--timeout` | `5.0` | Outgoing TCP connection timeout |
| `--telnet` | `auto` | Telnet mode: `auto`, `on`, or `off` |
| `--trace` | None | Append received remote bytes to a file |

Examples:

```bash
python3 wifitcpser.py -s 2400
python3 wifitcpser.py --ssid HOME
python3 wifitcpser.py --telnet on --trace trace.log
python3 wifitcpser.py -n @phonebook.txt -n 99=example.com:6400
```

## Basic Usage

Connect a terminal or VICE serial bridge to the emulator. On startup it should
display an emulator banner and `READY`.

### WiFi

Edit `wifi_list.txt` to define simulated networks:

```text
SSID,RSSI,ENCRYPTED
```

The included file contains:

```text
HOME,-55,*
BBS1,-62,*
PUBLIC,-80,
```

An `*` marks an encrypted network. The emulator requires a password for that
entry but does not validate it.

```text
ATW
ATW"HOME,my-password"
ATW"PUBLIC"
ATI3
ATI2
ATW0
```

### Phonebook

The default `phonebook.txt` uses this format:

```text
number=host:port
```

Examples:

```text
1=bbs.example.org:6400
2=example.org
```

Dial by number or by a direct host:

```text
ATD1
ATD"bbs.example.org:6400"
ATD"example.org"
```

If no port is specified, port `23` is used.

### Terminal and Result Settings

```text
ATE1
ATR0
ATV1
ATQ0
AT&P1
```

- `E0/E1` controls command-mode echo.
- `R0` sends CR-only modem output; `R1` sends CRLF.
- `V0/V1` selects numeric or verbose result codes.
- `Q0/Q1` enables or suppresses result codes.
- `&P0/&P1` disables or enables PETSCII command-mode conversion.

### Connect and Disconnect

```text
ATDT"bbs.example.org:23"
```

To return from Stream Mode to Command Mode:

1. Pause for one second.
2. Send `+++`.
3. Pause for one second.

The TCP connection remains open. Use `ATO` to resume it or `ATH` to hang up.

## Supported AT Commands

| Command | Description |
| :--- | :--- |
| `AT` | Return `OK` |
| `A/` | Repeat the last AT command |
| `+++` | Guarded return to Command Mode |
| `ATI0` | Banner and WiFi status |
| `ATI2` | Local IP address |
| `ATI3` | Simulated SSID |
| `ATI6` | Pseudo-MAC address |
| `ATW` | List networks |
| `ATW"SSID,PASSWORD"` | Join a simulated network |
| `ATW0` | Disconnect WiFi |
| `ATDhost[:port]` | Open a TCP connection |
| `ATDT...` | Dial with Telnet handling |
| `ATDP...` | Dial with PETSCII modem messages |
| `ATO` | Resume Stream Mode |
| `ATH` / `ATH0` | Hang up |
| `ATE0` / `ATE1` | Disable/enable echo |
| `ATV0` / `ATV1` | Numeric/verbose result codes |
| `ATQ0` / `ATQ1` | Result codes on/off |
| `ATR0` / `ATR1` | CR / CRLF output |
| `AT&P0` / `AT&P1` | PETSCII command-mode messages off/on |
| `ATZ` / `AT&F` | Hang up and reset in-memory settings |

## Unsupported (WiFi Card) AT Commands

The following commands are not implemented by this emulator and should not be
assumed to configure a real ESP8266/ESP01 or Zimodem-compatible WiFi card:

| Command | Unsupported function |
| :--- | :--- |
| `AT+CONFIG` | Interactive real-WiFi configuration menu |
| `ATB*` | Real serial baud, parity, and stop-bit configuration |
| `ATF*` | Hardware RTS/CTS or software XON/XOFF flow control |
| `ATA*` / `ATN*` | Incoming TCP server listeners and ring/auto-answer behavior |
| `ATC*` | Connection ID management and background connections |
| `ATP*` | Runtime phonebook editing through AT commands |
| `ATT*` / `ATL*` | Packet transmission and last-packet retransmission |
| `AT&W` / `AT&L` | Saving or loading persistent flash configuration |
| `AT&U*` | Firmware update and rollback |
| `AT&H*` | Downloadable hardware help files |
| `AT&T*` | Real NTP clock configuration |
| `AT&G*` | HTTP file streaming |
| `AT&S*` | Real network hostname or Telnet terminal-type configuration |
| `AT&M*` / `AT&D*` | Packet mask-out and delimiter configuration |
| `AT&Y*` | Hardware byte-level state-machine configuration |
| `ATS46`-`ATS57` | DCD, CTS, RTS, RI, DTR, and DSR GPIO/polarity settings |
| `ATS60` / `ATS61` | Listener restoration and network printer timeouts |

Some of these commands are intentionally recognized and ignored by the
parser for compatibility with common terminal initialization strings. That
recognition does not implement the command's hardware behavior.

Common initialization commands such as `ATB`, `ATC`, `ATF`, `ATL`, `ATM`,
`ATN`, `ATX`, `ATY`, `AT&C`, `AT&D`, `AT&K`, `AT&S`, and `AT&W` are accepted
and ignored so common terminal setup strings do not fail. They do not
implement real hardware behavior.

## Telnet Handling

With `--telnet auto`, Telnet negotiation is enabled only for port `23`.
Use `--telnet on` to enable it for every connection or `--telnet off` to
disable negotiation handling.

The emulator filters Telnet IAC sequences and negotiates Echo and SGA options
with common BBS software.

## VICE Setup

Point VICE's RS232 or serial bridge at:

```text
127.0.0.1:25232
```

The default terminal baud setting on the emulator is `1200`, and output
pacing can be changed with `-s`. If VICE or your terminal software has its own
serial baud setting, configure it consistently with the setup you use.

## Documentation

- [Comprehensive emulator manual](doc/manual.md)
- [C64-compatible modem guide](doc/c64_hayes_compatible_wifi_modem_guide.md)
