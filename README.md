# wifitcpser

Dial a BBS from a Commodore 64 or 128 terminal in VICE, or browse archived
web pages with a retro browser. wifitcpser runs on your computer and answers
AT commands like a classic Hayes modem, or like one of three real WiFi modems. A call opens a TCP connection
using your computer’s network.

You can keep a phonebook of favorite boards, connect to Telnet or TLS
services, and switch between ASCII and PETSCII output. The simulated WiFi
networks let you try the connection commands of a Zimodem-style card or
WiFi SIXFOUR (build 20160621182048) without programming any hardware.

| `--profile` | What it is |
| --- | --- |
| `generic` (default) | A classic Hayes AT modem. Not a card: no firmware is copied. A few commands are added for the network: WiFi simulation (`ATW`), secure calls (`ATDS`), a phonebook |
| `zimodem` | Zimodem 4.0.3 on an ESP8266 |
| `ultimate64` | The modem in an Ultimate 64 or Ultimate-II |
| `sixfour` | A WiFi SIXFOUR card, build 20160621182048 |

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