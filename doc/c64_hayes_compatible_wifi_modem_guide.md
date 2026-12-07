# C64 Hayes-Compatible WiFi Modem Guide

This guide explains how to initialize, configure, operate, and update a Hayes-compatible WiFi modem (such as those based on ESP8266/ESP01 firmware like Zimodem) for the Commodore 64 and Commodore 128.

This is a physical firmware reference, not the Python emulator command manual.
For the supported emulator subset see [manual.md](manual.md).

---

## 1. Initialization & First-Time Setup

1. **Terminal Baud Rate:** Configure your C64/C128 terminal software to **1200 baud** (the factory default for the modem).
2. **Startup Sequence:** Upon powering on, the modem displays its firmware version and host hardware details. It then reads its internal configuration file to restore your saved baud rate and reconnect to your previously configured WiFi network.
3. **First Run:** If no prior configuration exists, the modem defaults to 1200 baud and outputs `INITIALIZED`. 
4. **Ready State:** Once the terminal displays `READY`, the modem is in **Command Mode** and ready to accept `AT` commands.

---

## 2. Basic Configuration

### Connecting to WiFi & Setting Line Endings
1. **Interactive Setup:** Enter `AT+CONFIG` to launch the interactive configuration menu to connect to your wireless router, set flow control, and configure command-mode defaults.
2. **Carriage-Return Mode:** Commodore 8-bit machines do not require linefeeds (`\n`). Set the modem to Carriage-Return (`\r`) only mode:
   ```text
   ATR0
   ```
3. **Save Settings:** Write your configuration to non-volatile memory so it persists across reboots:
   ```text
   AT&W
   ```

### Changing the Baud Rate
To operate at a faster speed (e.g., 9600 baud):
1. Send the baud rate command to the modem:
   ```text
   ATB9600
   ```
2. Change your C64 terminal program's baud rate to match (`9600`) and reconnect.
3. Verify communication by typing `AT` (the modem should reply `OK`), then save the new baud rate permanently using `AT&W`.

> **Warning:** Most classic C64 terminal programs expect the modem to operate at **1200** or **2400** baud unless patched or using specialized high-speed serial drivers (such as UP9600).

---

## 3. Dialing & Hosting a BBS

### Dialing Out to a Telnet BBS
Ensure your terminal program is set to the appropriate character translation mode (e.g., **PETSCII/CBM Graphics** for Commodore BBSs, or **ANSI/ASCII** for PC BBSs).

To connect to a remote server (for example, `bbs.diskshop.ca` on port `23`):
```text
ATDT"bbs.diskshop.ca:23"
```
*Note: The `T` modifier enables Telnet translation during the session. To disconnect and return to Command Mode, pause for 1 second, type `+++`, and pause for 1 second (or use your terminal's hang-up function).*

### Hosting a Commodore BBS
To accept incoming Telnet connections for a C64 BBS program:
1. Set your BBS software to match the modem's idle baud rate (**1200 baud** by default) and select a standard Hayes-compatible modem driver (e.g., **Commodore 1670**).
2. Configure a persistent listener via `AT+CONFIG`, **or** configure your BBS software's modem initialization string to:
   ```text
   ATR0E0S0=1S41=1A6400
   ```
   * **What this string does:** Suppresses linefeeds (`R0`), disables command echo (`E0`), answers on the first ring (`S0=1`), switches incoming calls directly to Stream Mode (`S41=1`), and opens a listening server on TCP port `6400` (`A6400`).
   * *Tip:* Depending on your BBS software, you may also need to append `V0` (numeric result codes) or `X1` (extended result codes) to the initialization string.

---

## 4. Upgrading Firmware

You can update or roll back the modem's firmware over WiFi directly from your terminal program:

* **Check for Updates:**
  ```text
  AT&U
  ```
* **Upgrade to Latest Firmware:**
  ```text
  AT&U6502
  ```
* **Install/Revert to a Specific Version:** (Replace `x` with the target firmware revision number)
  ```text
  AT&U=x
  ```

---

## 5. AT Command Reference

*All commands are case-insensitive unless specified inside quoted arguments.*

### General & Information Commands
| Command | Description |
| :--- | :--- |
| `A/` | Repeats the last executed command. |
| `+++` | **Escape Sequence:** With a 1-second pause before and after (and no trailing characters), disconnects/exits the current streaming connection back to Command Mode. |
| `ATZ` | Closes all open socket connections (preserving WiFi AP connection), stops all listeners, and resets the command processor to the saved configuration (preserving current baud rate and WiFi). |
| `ATI` / `ATI0` | Displays the startup banner, including firmware version and WiFi connection status. |
| `ATI1` | Displays common variable settings and common `S` registers. |
| `ATI2` | Displays the modem's current local IP address. |
| `ATI3` | Displays the currently connected Wireless Router (SSID) info. |
| `ATI4` | Displays only the current firmware version number. |
| `ATI5` | Displays all variable settings and all `S` registers. |
| `ATI6` | Displays the modem's MAC address. |
| `ATI7` | Displays the current formatted NTP time (see `AT&T`). |
| `ATI8` | Displays the firmware build date and time. |

### WiFi Network Commands (`ATW`)
| Command | Description |
| :--- | :--- |
| `ATW` | Scans and lists all wireless access points in range (`SSID`, `RSSI`, and `*` if encrypted). |
| `ATWn` | Lists up to `n` (`n > 0`) wireless access points in range. |
| `ATW"[SSID],[PASSWORD]"` | Connects to the specified wireless access point using the provided password. |
| `ATWP` | Modifier `P` can be added to any `ATW` form to process arguments and output results in **PETSCII**. |

### Dialing & Outgoing Connections (`ATD`, `ATC`, `ATH`, `ATO`)
| Command | Description |
| :--- | :--- |
| `ATD` | Starts a streaming session on the currently selected open connection. |
| `ATDn` | Starts a streaming session on the previously opened connection with ID `n` (`n > 0`). |
| `ATD"[HOST]:[PORT]"` | Opens a direct streaming connection to the specified host and port. |
| `ATDnnnnnnn` | Dials a 7-digit number (`0-9`) stored in the phonebook (`ATP`) using its saved modifiers. |
| `ATO` | Re-enters Stream Mode on the current/previous connection using previous settings. |
| `ATC` | Shows current connection info: `[STATE] [ID] [HOST]:[PORT]`. |
| `ATC0` | Lists all active network connections and server listeners (`ATA`). |
| `ATCn` | Switches the active/current connection to connection ID `n` (`n > 0`). Returns `ERROR` if ID does not exist. |
| `ATC"[HOST]:[PORT]"` | Opens a new background connection (assigning a new ID and making it current) without entering Stream Mode. *Quotes and colon are required.* |
| `ATH` | Hangs up (disconnects and deletes) **all** open connections. Does not close server listeners. |
| `ATH0` | Hangs up the currently active connection. |
| `ATHn` | Hangs up the open connection with ID `n` (or closes server listener `n` without dropping existing client connections). |

> **Connection Modifiers (`P`, `T`, `E`, `X`):**
> You can append modifiers to `ATD`, `ATC`, `ATA`, and `ATP` commands (e.g., `ATDP`, `ATCT`, `ATAE`, `ATPX`):
> * **`P` (PETSCII):** Translates incoming connection data to PETSCII.
> * **`T` (Telnet):** Translates streaming data according to the Telnet protocol.
> * **`E` (Echo):** Enables terminal echo during the streaming session.
> * **`X` (XON/XOFF):** Enables XON/XOFF software flow control during the streaming session.

### Server Listeners & Answering (`ATA`, `ATN`)
| Command | Description |
| :--- | :--- |
| `ATA` | Answers a ringing server listener, switching the last rung connection into Stream Mode. |
| `ATAn` | Starts a TCP server listening on port `n`. Generates `RING` messages per `ATS0`, followed by `CONNECT`. Automatically enters Stream Mode if `ATS41 > 0`. Supports `P`, `T`, `E`, `X` modifiers (`ATAPn`, `ATATn`, `ATAEn`, `ATAXn`). |
| `ATN0` | Shuts down all active server listeners while leaving existing client connections open. |
| `ATNn` | When `n > 0`, functions identically to `ATAn`. |

### Phonebook Commands (`ATP`)
| Command | Description |
| :--- | :--- |
| `ATP` | Lists all stored phonebook entries (Number, Modifiers, Host, and Port). |
| `ATP"[NUMBER]=[HOST]:[PORT]"` | Adds or updates a 7-digit phonebook entry. Supports modifiers `ATPP`, `ATPT`, `ATPE`, and `ATPX`. |
| `ATP"[NUMBER]=DELETE"` | Deletes the specified 7-digit entry from the phonebook. |

### Serial, Flow Control & Formatting (`ATB`, `ATE`, `ATF`, `ATQ`, `ATR`, `ATV`, `ATX`)
| Command | Description |
| :--- | :--- |
| `ATBn` | Sets a new serial baud rate `n` (takes effect immediately). |
| `ATB"n,xYz"` | Sets baud rate `n`, data bits `x`, parity `Y` (`E`, `O`, `M`, or `N`), and stop bits `z`. |
| `ATE0` / `ATE1` | Disables (`0`) or enables (`1`) command-mode terminal character echo. |
| `ATF0` | Enables hardware **RTS/CTS** flow control. |
| `ATF1` | Enables software **XON/XOFF** flow control. |
| `ATF2` | Enables XON/XOFF, sets XON, and automatically switches to XOFF after receiving a single packet in command mode. |
| `ATF3` | Similar to `ATF2`, but defaults to XOFF; receiving an XON from the host triggers one packet (or an empty `[ 0 0 0 ]` packet) before reverting to XOFF. |
| `ATF4` | Disables flow control for command mode. |
| `ATQ0` / `ATQ1` | Enables (`0`) or disables (`1` - Quiet Mode) modem response codes. |
| `ATR0` | End-of-line sends Carriage Return only (`\r`, `$0D`). *(Recommended for C64/C128)* |
| `ATR1` | End-of-line sends CR+LF (`\r\n`, `$0D0A`). |
| `ATR2` | End-of-line sends LF+CR (`\n\r`, `$0A0D`). |
| `ATR3` | End-of-line sends Line Feed only (`\n`, `$0A`). |
| `ATV0` / `ATV1` | Sets numeric/terse response codes (`0`) or verbose word response codes (`1`). |
| `ATX0` / `ATX1` | Disables (`0`, e.g., `1`/`CONNECT`) or enables (`1`, e.g., `5`/`CONNECT 2`) extended response codes. |

### Packet Transmission (`ATT`, `ATL`)
| Command | Description |
| :--- | :--- |
| `ATT"[MESSAGE]"` | Transmits `[MESSAGE]` followed by `\r\n` over the current connection. |
| `ATTn` | Transmits the exact `n` (`n > 0`) raw bytes immediately following the command's `\n` over the current connection. |
| `ATTP"[MESSAGE]"` | Translates `[MESSAGE]` from PETSCII to ASCII and transmits with `\r\n`. |
| `ATTPn` | Translates `n` bytes from PETSCII to ASCII and transmits over the current connection. |
| `ATT+"[MESSAGE]"` | Transmits `[MESSAGE]` and returns its **CRC8** checksum instead of `OK` upon success. |
| `ATL0` / `ATLn` | Re-sends the most recently transmitted data packet on the current connection (`0`) or connection ID `n`. |

### Extended Configuration & Utilities (`AT&`)
| Command | Description |
| :--- | :--- |
| `AT&H` / `AT&H6502` | Displays brief help, or downloads the full help file from the web (`&H6502` forces web download). |
| `AT&L` | Reloads the last saved configuration from flash memory. |
| `AT&W` | Saves current settings to flash: WiFi (`ATW`), baud (`ATB`), EOL (`ATR`), flow control (`ATF`), echo (`ATE`), extended/verbose/quiet (`ATX`/`ATV`/`ATQ`), PETSCII (`AT&P`), pin states (`ATS46`-`S58`), rings (`ATS0`), stream/restore listeners (`ATS41`/`ATS60`), and printer spec (`AT+PRINT`). |
| `AT&F` / `AT&F86` | Restores factory defaults (`&F86` also reformats the internal SPIFFS filesystem). |
| `AT&O0` / `AT&O1` | Enables (`1`) or disables/views (`0`) the internal serial-reception debug log. |
| `AT&U` / `AT&U6502` / `AT&U=x` | Checks for firmware updates, flashes the latest release (`6502`), or flashes specific version `x`. |
| `AT&Kn` | Alternative flow control syntax: `0,1,2` = disabled; `3,6` = RTS/CTS; `4,5` = XON/XOFF. |
| `AT&Pn` | When `n > 0`, translates all **Command Mode** input and output to/from PETSCII (does not affect Stream Mode or packet payloads). |
| `AT&Nx` | Displays the current hardware status of ESP I/O pin `x`. |
| `AT&Mn` / `AT&M` | Adds byte `n` to the command-mode incoming packet mask-out list (`AT&M` clears the list). Appending `C`, `N`, or `A` on the same line scopes it to that connection/listener. |
| `AT&Dn` / `AT&D` | Adds byte `n` as a packet delimiter byte for command-mode packets shorter than `ATS40` (`AT&D` clears the list). Can be scoped with `C`, `N`, or `A` on the same line. |
| `AT&S"40=[HOSTNAME]"` | Sets the modem's network hostname. |
| `AT&S"41=[TERMTYPE]"` | Sets the Telnet `TERMTYPE` negotiation response string. |
| `AT&T"[TZ],[FMT],[URL]"` | Configures the NTP clock (Java `SimpleDateFormat` syntax with `%` escapes). Use `DISABLE` to turn off. |
| `AT&G"[HOST]:[PORT]/[FILE]"` | Streams a file via HTTP formatted as standard packets (channel `0`, file length, 8-bit checksum, then payload). Press `CTRL-C` (ASCII 3) to abort. Respects `ATS44` delays and XON/XOFF. |
| `AT&Y` / `AT&Yn` / `AT&Y"[CODE]"` | Configures or resets (`AT&Y`) a byte-level State Machine (`AT&Yn` switches to decimal state `n`). Format: `MMcCCNN...` (`MM` = hex byte match or `00` wildcard; `c` = command [`e`=eat, `p`=push to queue, `d`=send byte, `q`=send queue, `x`=flush queue, `r`=replace with hex `CC`]; `C` = secondary command or `-`; `NN` = next state). |

---

## 6. S-Registers (`ATS`)

Set registers using `ATSn=v` (where `n` is the register number and `v` is the value).

| Register | Default | Description |
| :--- | :--- | :--- |
| `ATS0` | `0` | Number of `RING` messages before auto-answering an incoming server listener connection. |
| `ATS1` | `0` | *Unimplemented* (always returns `OK`). |
| `ATS2` | `43` (`+`) | Escape character ASCII decimal value (`0–255`). |
| `ATS3` | `13` (`\r`) | Carriage Return character ASCII decimal value (`0–127`). |
| `ATS4` | `10` (`\n`) | Line Feed character ASCII decimal value (`0–127`). |
| `ATS5` | `8` (`BS`) | Backspace character ASCII decimal value (`0–32`). |
| `ATS6`–`39` | — | *Unimplemented* (always returns `OK`). |
| `ATS40` | `127` | Maximum packet size in bytes for command-mode connections (`n > 0`). |
| `ATS41` | `0` | When `> 0`, incoming listener connections immediately enter Stream Mode (`0` = stay in Command Mode). |
| `ATS42` | `0` | Sets expected CRC8 checksum for an attached Transmit command (e.g., `ATS42=123T"MSG"`). |
| `ATS43` | `0` | Sets a temporary standby baud rate `n` for the next incoming/outgoing connection only (cleared by `ATZ`). |
| `ATS44` | `0` | Sets an automatic inter-byte delay of `n` milliseconds when writing to the serial port (useful for slow hosts without flow control). |
| `ATS45` | `0` | Packet/`AT&G` delivery format: `0` = raw binary with binary headers; `1` = 78-char HEX streams with hex headers; `2` = decimal digits with decimal headers. |
| `ATS46` | `0` | **DCD** polarity: `0` = HIGH is online, `1` = LOW is online, `2` = always HIGH, `3` = always LOW. |
| `ATS47` | `2` | **DCD** GPIO pin number. |
| `ATS48` | `0` | **CTS** polarity: `0` = HIGH is active, `1` = LOW is active, `2` = always HIGH, `3` = always LOW. |
| `ATS49` | `5` (`0` on ESP01) | **CTS** GPIO pin number. |
| `ATS50` | `0` | **RTS** polarity: `0` = HIGH is active, `1` = LOW is active, `2` = always HIGH, `3` = always LOW. *(N/A on ESP01)* |
| `ATS51` | `4` | **RTS** GPIO pin number. *(N/A on ESP01)* |
| `ATS52` | `0` | **RI** (Ring Indicator) polarity: `0` = HIGH is active, `1` = LOW is active, `2` = always HIGH, `3` = always LOW. *(N/A on ESP01)* |
| `ATS53` | `14` | **RI** GPIO pin number. *(N/A on ESP01)* |
| `ATS54` | `0` | **DTR** polarity: `0` = HIGH is active, `1` = LOW is active, `2` = always HIGH, `3` = always LOW. *(N/A on ESP01)* |
| `ATS55` | `12` | **DTR** GPIO pin number. *(N/A on ESP01)* |
| `ATS56` | `0` | **DSR** polarity: `0` = HIGH is active, `1` = LOW is active, `2` = always HIGH, `3` = always LOW. *(N/A on ESP01)* |
| `ATS57` | `13` | **DSR** GPIO pin number. *(N/A on ESP01)* |
| `ATS60` | `0` | When `> 0`, immediately saves active server listeners and restores them automatically on reboot (`0` to clear). |
| `ATS61` | `5` | Timeout in seconds (`n > 0`) for network print job streams (`AT+PRINT`). |
---

## 7. Serial buffering and carrier behavior

The Zimodem 4.0.3 source defines a 4096-byte serial output ring (4095 usable).
The streaming loop checks serial output permission and available queue space
before consuming TCP data. When the computer deasserts RTS (the modem's CTS
input), TCP reads and serial output can pause; unread bytes remain in the
network stack and TCP backpressure can reach the server. TCP buffer capacity
depends on the platform. S40 is a packet-size setting, not the serial ring size.

Connection-state evaluation considers unread TCP data and pending serial
output, but stream exit and connection cleanup can affect DCD timing. This is
not an unconditional guarantee of carrier remaining active until all bytes
are physically transmitted. S10 is not implemented in the analyzed Zimodem
firmware; the Python emulator implements its own Hayes-style S10 delay.

Unlike physical GPIO signals, VICE IP232 carries DCD in-band with payload and
does not transport RTS. See [IP232_ANALYSIS.md](IP232_ANALYSIS.md) for the
transport comparison and limitations. These observations are source-based,
not physical hardware measurements.

Source: [Zimodem firmware](https://github.com/bozimmerman/Zimodem), especially
[zstream.ino](https://github.com/bozimmerman/Zimodem/blob/master/zimodem/zstream.ino),
[serout.h](https://github.com/bozimmerman/Zimodem/blob/master/zimodem/serout.h),
and [wificlientnode.ino](https://github.com/bozimmerman/Zimodem/blob/master/zimodem/wificlientnode.ino).
