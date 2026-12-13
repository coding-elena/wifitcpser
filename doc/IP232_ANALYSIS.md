# wifitcpser 1.3.0 and VICE IP232

This document describes the emulator’s serial transport. See the
[manual](manual.md) for setup, profile defaults and command syntax.

## VICE and the serial link

The VICE details below come from the earlier static analysis of the linked
source branches. They have not been retested on a specific VICE build.

SwiftLink is an ACIA interface, not a modem. VICE emulates the ACIA; wifitcpser supplies the Hayes modem over TCP. IP232 carries serial bytes and in-band handshake events. RTS is not sent to the modem. VICE's ACIA receive alarm stops when RTS is inactive (after any outstanding receive event). The network backend then stops consuming the stream. Host TCP buffers absorb data until TCP backpressure applies. Polling the ACIA status register returns cached network signal state; it does not independently consume pending IP232 events. DCD/RI events behind payload therefore wait for receive processing to resume. DCD visibility also depends on local DTR. CTS/DSR are synthesized by the backend.

| Wire bytes | Modem to VICE | VICE to modem |
|---|---|---|
| FF 00 | DCD off, RI off | DTR off |
| FF 01 | DCD on, RI off | DTR on |
| FF 02 | DCD off, RI on | Not used |
| FF 03 | DCD on, RI on | Not used |
| FF FF | Literal FF | Literal FF |

wifitcpser emits DCD events only. The RI combinations above describe the
VICE protocol. Raw TCP mode carries no IP232 controls or byte stuffing.

## Buffering in each direction

**Server to computer.** `remote_room()` checks the combined length of
`Throttle.queue` and `Throttle.wire`. Remote reads pause at the configured
threshold. Modem replies and IP232 expansion can exceed that threshold.
During XOFF the zimodem profile immediately stops reading. Other profiles
can continue up to the threshold. XOFF holds serial output, including DCD.

**Computer to server.** The event loop reserves space in `remote_tx` for
Telnet expansion and escape handling. Under pressure it pauses serial
input, which can delay a DTR event in that same stream. A queue overflow
aborts the call. HTTP headers have separate staging and size limits.

Both relay paths retain partial writes on nonblocking sockets. TCP buffers
in the OS and the emulated ACIA receive register are separate. A successful
write cannot establish that the C64 has processed a byte.

## Ordering and cancellation

1. `Throttle.queue` holds unencoded bytes. The parallel `payload` flags
   distinguish remote data from modem replies and echo.
2. Each control offset counts unencoded bytes before that event. A batch
   ends at the next control or change of data type. Removing bytes reduces
   pending offsets. Only serial data goes through `IP232.encode()`.
3. `wire` holds the encoded batch or raw control until accepted by the
   socket. A partial write finishes before the next batch. Controls do
   not use the baud pacing budget.
4. `discard_payload()` removes queued call data, recalculates offsets and
   preserves local replies and controls. If the first byte of a doubled
   FF has gone out, it retains the second FF to complete the pair.
   Already accepted socket bytes cannot be recalled.

### Remote close

On EOF or a receive error the modem stops reading and clears unsent remote
TX data. A send error alone still permits incoming reads. A connection
that never reaches EOF may require a local hang-up.

- `eof` starts the carrier delay immediately. `drain` first waits for the
  serial queue, wire buffer and controls to empty. A blocked read can
  delay EOF detection, so neither drain timer limits a live call.
- `--drain-timeout` measures elapsed time from EOF and retains pending data.
  `--drain-idle-timeout` measures time since EOF or the last successful
  remote payload write to the serial socket. Partial writes count. Local
  replies and controls do not. Idle expiry drops remaining call data and
  releases XOFF. Both options default to off. Idle expiry takes priority
  if both are observed together. Neither timer runs once S10 starts.
- S10 uses tenths of a second. Disabled or zero adds no delay. 255 waits
  indefinitely. On expiry with `AT&C1`, the retained data precedes DCD
  off (`FF 00`), then `NO CARRIER` unless quiet. `AT&C0` keeps DCD on.
  The serial socket stays open. A held output queue can delay visibility.

### Local cancellation

`ATH`, `ATH0`, a falling DTR under `&D2` or `&D3`, `ATZ` and `AT&F`
cancel both directions on direct and proxy calls. They release XOFF and
cancel pending drain and S10 timers. `&D0` ignores DTR and `&D1` returns
to command mode while keeping the call open.

## Reading debug logs

| Marker | Meaning |
| --- | --- |
| TCP RX PAUSED / RESUMED | Remote read eligibility changed |
| TCP EOF | Remote receive ended, possibly after a logged error |
| DRAIN START / COMPLETE | Drain policy entered / queues emptied |
| DRAIN TIMEOUT | Total limit reached, output retained |
| DRAIN IDLE TIMEOUT | Idle limit reached, call payload cancelled |
| HANGUP reason= | Explicit abort with discard counters |
| S10 expired | Logical hang-up is due |
| IP232 DCD QUEUED | Carrier change scheduled |
| SERIAL TX / IP232 CONTROL TX | Bytes staged before socket write |
| MODEM RESULT | Result generated, possibly suppressed or waiting |

The scheduled DCD state is not an acknowledgment from VICE. Check a wire
capture for actual order. Debug output can expose credentials.

## Verification

Run from the project root.

```bash
python3 -m unittest -v test_profiles test_ip232_order test_drain
```

The tests cover profiles, ordered events, fragmented input, partial writes,
timeouts, cancellation and redial. For a live VICE check, pause RTS during
a large transfer, close the server, resume reception and verify the final
bytes and DCD order. The earlier report of possible split FF handling in
VICE still needs verification against a pinned revision.

## Historical hardware comparison

| Property | VICE IP232 | Zimodem 4.0.3 | Ultimate 64 |
|---|---|---|---|
| RTS | Indirect TCP backpressure | Serial flow control | Internal ACIA handshake |
| Buffer | Host TCP + ACIA register | 4095-byte usable output ring + UART | 512-byte relay + 255-byte usable ACIA ring |
| Carrier | Ordered in-band event | GPIO, pending output considered, cleanup dependent | Internal handshake, EOF may precede ring drain |

These are estimates from prior source analysis. The profile settings are
approximations. Physical modem behavior has not been independently tested.

## Source references
- [VICE rs232net.c](https://github.com/VICE-Team/svn-mirror/blob/main/vice/src/rs232drv/rs232net.c): getc, get_status, set_status.
- [VICE rs232.h](https://github.com/VICE-Team/svn-mirror/blob/main/vice/src/rs232drv/rs232.h): IP232 constants.
- [VICE aciacore.c](https://github.com/VICE-Team/svn-mirror/blob/main/vice/src/aciacore.c): handshake and receive alarm.
- [Zimodem](https://github.com/bozimmerman/Zimodem): zstream, serout, wificlientnode.
- [Ultimate modem](https://github.com/GideonZ/1541ultimate/blob/master/software/io/acia/modem.cc) and [ACIA](https://github.com/GideonZ/1541ultimate/blob/master/software/io/acia/acia.cc).
