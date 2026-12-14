# wifitcpser

Dial a BBS from a Commodore 64 or 128 terminal in VICE, or browse archived
web pages with a retro browser. wifitcpser runs on your computer and answers
Hayes-style AT commands like a WiFi modem. A call opens a TCP connection
using your computer’s network.

You can keep a phonebook of favorite boards, connect to Telnet or TLS
services, and switch between ASCII and PETSCII output. The simulated WiFi
networks let you try the connection commands of a Zimodem-style card or
WiFi SIXFOUR (`c64wifi2021`) without programming any hardware.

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