# wifitcpser

Dial a BBS from a Commodore 64 or 128 terminal in VICE, or browse archived
web pages with a retro browser. wifitcpser runs on your computer and answers
Hayes-style AT commands like a WiFi modem. A call opens a TCP connection
using your computer’s network.

You can keep a phonebook of favorite boards, connect to Telnet or TLS
services, and switch between ASCII and PETSCII output. The simulated WiFi
networks let you try the connection commands of a Zimodem-style card
without programming any hardware.

## Requirements

- Python 3 with the standard library
- VICE and a C64 or C128 terminal program, or a TCP serial client
- Network access to the services you want to call

Download `wifitcpser.py` and run it from a writable directory. On Windows,
use `py -3` in place of `python3` if needed.

## Quick start

Start the modem with a simulated WiFi connection so you can dial immediately.

```bash
python3 wifitcpser.py --ssid HOME
```

1. In VICE, set the RS-232 network device to `127.0.0.1:25232` and enable
   IP232. For device 1, the VICE command-line options are
   `-rsdev1 "127.0.0.1:25232" -rsdev1ip232`.
2. Select that device in your serial setup and set the terminal and VICE
   to 1200 baud. After `READY`, type `AT` and press Return. Expect `OK`.
3. Dial a board with `ATD"host:port"`. Replace `host:port` with its address
   from the [C64 BBS List](https://www.c64bbslist.com/). The default port is 23.

After `CONNECT`, your keystrokes go to the board. To return to command mode,
pause for one second, type `+++` **without pressing Return**, then wait
another second. When you see `OK`, enter `ATH` to hang up or `ATO` to resume.

### Try a local call

You can check the entire dial sequence without relying on a public BBS.
Run a local HTTP server in a second terminal from a directory of public files.

```bash
python3 -m http.server 8000 --bind 127.0.0.1
```

From the retro terminal, dial the server.

```text
ATD"127.0.0.1:8000"
```

Expect `CONNECT`. The server waits for an HTTP request, so a blank screen
is normal. Use the escape sequence above and hang up. Stop the HTTP server
with Ctrl+C.

## Everyday use

### Simulated WiFi

Without `--ssid`, the modem starts disconnected. On first run it creates
`wifi_list.txt` with sample networks. Enter these commands one at a time
to list networks, join the open network and check its name and IP address.

```text
ATW
ATW"PUBLIC"
ATI3
ATI2
```

Each line in `wifi_list.txt` contains an SSID, signal strength and an optional
`*` for a password prompt. For example, `HOME,-55,*` accepts
`ATW"HOME,demo"`. Use a dummy password. The emulator checks only that a
password was supplied. The connection survives a VICE reconnect until
you enter `ATW0` or restart the emulator.

### Phonebook

Save one `number=host:port` entry per line in `phonebook.txt`. For example,
save the local server as `1=127.0.0.1:8000`. Restart the modem with the file
and dial it with `ATD1`.

```bash
python3 wifitcpser.py --ssid HOME -n @phonebook.txt
```

You can also supply entries directly with `-n 1=127.0.0.1:8000`. Repeat
`-n` to combine files and individual entries. No phonebook loads automatically.

### Terminal settings

| Command | When to use it |
| --- | --- |
| `ATI0` | Check the modem version, WiFi state and IP address |
| `ATE0` / `ATE1` | Turn modem echo off if letters appear twice, or back on |
| `ATR0` / `ATR1` | Choose CR or CRLF for modem replies |
| `AT&P1` / `AT&P0` | Enable or disable ASCII-to-PETSCII output conversion |
| `ATDX"host:port"` | Use XON/XOFF for this call |
| `ATDS"host:port"` | Open a TLS connection. Start with `--verify-tls` to check certificates |
| `ATZ` | Hang up and reset modem settings while keeping the simulated WiFi state |

Leave PETSCII conversion off for PETSCII boards and terminals that already
translate ASCII. For a terminal that expects CR and verbose replies,
try `ATE1V1Q0R0`.

## Browse the archived web

Start [TimeBackProxy](https://github.com/coding-elena/timebackproxy) in
its own directory. This example requests 1996 captures and simplifies
pages for text browsers.

```bash
python3 timebackproxy.py --date 1996 --info --textmode
```

Restart wifitcpser in a separate terminal.

```bash
python3 wifitcpser.py --ssid HOME --proxy 127.0.0.1:8888
```

Open `http://www.yahoo.com/` in your retro browser. Keep the browser’s
proxy settings empty. To try another year, open `http://snapshot/1997`.
The available captures depend on the archive.

The modem redirects direct HTTP calls on port 80 to TimeBackProxy. It
supports one GET or HEAD request per call. Phonebook entries, TLS calls
and other ports bypass the proxy. Keep the unencrypted proxy connection
on a trusted network.

## Modem profiles

Choose a profile with `--profile`. The profiles approximate different modem
settings and share the same AT commands. RX is data going to the retro
computer. TX is data going to the server.

| Profile | RX threshold | TX queue | Baud | Carrier loss | S10 | EOL |
| --- | ---: | ---: | ---: | --- | --- | --- |
| generic (default) | 8192 | 8192 | 1200 | drain | 14 | CRLF |
| zimodem | 4095 | 4096 | 1200 | drain | off | CRLF |
| ultimate64 | 512 | 2048 | 38400 | eof | off | CR |

For a slow terminal that needs time to display the end of a page, use
`drain`. It waits for queued output to reach the serial socket before
starting the S10 carrier-loss delay. With `eof`, the delay starts as soon as
the modem detects the remote close. Both keep DCD changes in order with
queued data. Socket writes cannot confirm that the C64 has read the bytes.

### When a connection stalls

Both drain timers are off by default. In `drain` mode, use the idle timer
if you want to give up only when delivery stops.

```bash
python3 wifitcpser.py --ssid HOME --drain-idle-timeout 10
```

At 1200 baud, 4 KiB takes about 34 seconds to send. Each successful payload
write restarts the 10-second timer. If it expires, the modem discards unsent
call data, releases XOFF and starts S10. The timer begins only after the
modem detects the remote close. It cannot end a stalled live connection.

By contrast, `--drain-timeout` limits total waiting time and preserves
queued output. If both timers are enabled, the first observed expiry
starts S10. A local `ATH`, modem reset or DTR hang-up cancels pending call
data in both directions. Bytes already accepted by the OS cannot be recalled.

## Command-line options

Run `python3 wifitcpser.py --help` for the full syntax. Explicit options
override profile settings. Buffer sizes are in bytes.

| Option | Default | Purpose |
| --- | --- | --- |
| `--bind ADDRESS`, `-v PORT` | `127.0.0.1`, `25232` | Listen for the serial client |
| `--ip232`, `--no-ip232` | IP232 | Select IP232 or raw TCP to match your client |
| `--ssid NAME`, `-n SOURCE` | None | Start connected and load optional phonebook entries |
| `--profile NAME` | `generic` | Select a row from the profile table |
| `-s BAUD` | Profile | Pace output at about baud ÷ 10 bytes/s. Use 0 for unlimited output |
| `--rx-buffer N`, `--tx-buffer N` | Profile | Set the remote read threshold and transmit queue limit, each at least 8 |
| `--carrier-loss MODE` | Profile | Choose `drain` or `eof` |
| `--drain-idle-timeout SEC` | Off | Drop unsent call data after a pause in delivery |
| `--drain-timeout SEC` | Off | Start the carrier-loss delay after a fixed wait |
| `--s10 N` | Profile | Enable S10 in tenths of a second. 0 is immediate and 255 waits indefinitely |
| `--eol MODE` | Profile | Choose `cr` or `crlf` for modem replies |
| `--timeout SEC` | 5 | Limit the outgoing connection attempt |
| `--telnet MODE` | `auto` | Negotiate Telnet on port 23 only, always (`on`) or never (`off`) |
| `--verify-tls` | Off | Verify TLS certificates for secure calls |
| `--proxy HOST:PORT` | Off | Forward eligible HTTP requests to a proxy |
| `--log`, `--debug-io` | Off | Show commands and replies or detailed byte and queue activity |
| `--trace FILE` | Off | Append incoming remote bytes before Telnet filtering |

Keep the default loopback address unless you trust the network. Logs and
traces can contain passwords and private conversations.

## Compatibility and troubleshooting

- **No response to AT.** Check the host, port and IP232 setting at both
  ends. The modem accepts one serial client at a time. A second gets `BUSY`.
- **Using a raw TCP terminal.** Start with `--no-ip232 --ssid HOME`.
  In another terminal, try
  `socat STDIO,raw,echo=0,escape=0x1d TCP:127.0.0.1:25232,nodelay`.
- **Unexpected disconnects.** Check `--debug-io` for DTR changes. By
  default, dropping DTR hangs up (`AT&D2`) and DCD follows the call
  (`AT&C1`). The serial connection stays open between calls.
- **Flow control.** IP232 carries DTR and DCD. It has no direct RTS/CTS
  signals. If VICE pauses reads, TCP buffering can delay backpressure.
  Use `ATDX` with a terminal that supports XON/XOFF.
- **Hardware limits.** The emulator supports outgoing calls only. It has
  no incoming listener for BBS callers, automatic answering, hardware UART
  timing or persistent modem settings.

## Further reading

See the [emulator manual](doc/manual.md) for the full AT command reference,
result codes, flow control and IP232 details. The command set draws on
[ZiModem](https://github.com/bozimmerman/Zimodem).

To run the bundled regression tests from the project directory, use

```bash
python3 -m unittest -v
```
