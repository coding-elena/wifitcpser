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
| `-n` | `phonebook.txt` | Phonebook file or command-line entry |
| `--timeout` | `5.0` | TCP connection timeout in seconds |
| `--telnet` | `auto` | Telnet handling: `auto`, `on`, or `off` |
| `--trace` | none | Append raw remote-stream bytes to a file |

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

At startup the emulator creates `wifi_list.txt` and `phonebook.txt` if they do
not exist. A C64-style client receives the emulator banner, WiFi state, IP
address, and `READY` line, for example:

```text
C64-WIFI-MODEM-EMU V1.1.0 (ESP8266)
BAUD: 1200 | WIFI: NOT CONNECTED | IP: 0.0.0.0
READY
```

Multiple TCP clients are not allowed: while one client is connected, another
client receives `BUSY`.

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
| `AT&P0` | Disables PETSCII modem output |
| `AT&P1` | Enables PETSCII modem output |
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
| `NO CARRIER` | WiFi disconnected or host connection failed |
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

Repeating `-n` adds entries. Unless `-n` is used, the default file is
`phonebook.txt`.

### Direct Dial

```text
ATD"bbs.example.org:23"
ATD"example.org"
ATDT"bbs.example.org:23"
ATDP"example.org:23"
```

If no port is included, port `23` is assumed. `ATDT` enables the emulator's
Telnet filter for that dial because the emulator recognizes `T` as a dial
modifier. `ATDP` enables PETSCII conversion of modem messages.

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

---

## 7. PETSCII and Characters

With `AT&P1`, command-mode output is converted from ASCII to PETSCII. Typed
bytes are converted back to ASCII for command parsing. The conversions are
limited to the common C64/PETSCII character ranges.

`ATDP` also marks the dial as using PETSCII modem messages. Stream payload
bytes themselves are not automatically converted.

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
| `ATDT` | Dial with Telnet handling |
| `ATDP` | Dial with PETSCII modem messages |
| `ATO` | Return to the active connection |
| `ATH` / `ATH0` | Hang up |
| `ATE0` / `ATE1` | Echo off/on |
| `ATV0` / `ATV1` | Numeric/verbose results |
| `ATQ0` / `ATQ1` | Results on/off |
| `ATR0` / `ATR1` | CR / CRLF modem output |
| `AT&P0` / `AT&P1` | PETSCII command-mode messages off/on |
| `ATZ` / `AT&F` | Hang up and reset defaults |

The following common modem commands are deliberately accepted and ignored:

```text
ATB, ATC, ATL, ATM, ATN, ATX, ATY,
AT&C, AT&D, AT&K, AT&S, AT&W
```

This makes common terminal initialization strings less likely to report
`ERROR`, but it does not implement their real hardware behavior.

Important unsupported commands include real baud reconfiguration (`ATB`),
server listeners (`ATA` / `ATN`), connection IDs (`ATC`), flow control
pins/registers (`ATF`), packet commands (`ATT` / `ATL`), persistent flash
settings (`AT&W` / `AT&L`), firmware updates (`AT&U`), and NTP or printer
commands.

Register syntax such as `ATS0=0`, `ATS12=1`, or `ATS12?` is accepted by the
command parser and ignored; no S-register value is stored or implemented.

---

## 9. Diagnostics

Use `--trace` to capture bytes received from the remote host:

```text
python3 wifitcpser.py --trace trace.log
```

The emulator also prints status information to the terminal:

* TCP clients accepted/rejected
* Dial host and port
* Telnet mode
* AT commands
* Connection and hang-up events
* Escapes to Command Mode
* TCP session errors
