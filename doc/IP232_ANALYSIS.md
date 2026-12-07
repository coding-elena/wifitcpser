# Current profile implementation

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

## Historical transport analysis

The following describes the earlier transport-only patch; its fixed queue size, blocking writes and lack of profiles are superseded by the implementation above.

# VICE IP232: flow control, buffering and carrier ordering

## Scope
Analysis of the VICE ACIA/network backend and an update to wifitcpser based on the 2026-12-06 10:09:04 source snapshot. This is a transport fix, not a new hardware modem profile.

## VICE architecture
SwiftLink is an ACIA interface, not a modem. VICE emulates the ACIA; wifitcpser supplies the Hayes modem over TCP. IP232 carries serial bytes and in-band handshake events. RTS is not sent to the modem. VICE's ACIA receive alarm stops when RTS is inactive (after any outstanding receive event). The network backend then stops consuming the stream. Host TCP buffers absorb data until TCP backpressure applies. Polling the ACIA status register returns cached network signal state; it does not independently consume pending IP232 events. DCD/RI events behind payload therefore wait for receive processing to resume. DCD visibility also depends on local DTR. CTS/DSR are synthesized by the backend.

| Wire bytes | Modem to VICE | VICE to modem |
|---|---|---|
| FF 00 | DCD off, RI off | DTR off |
| FF 01 | DCD on, RI off | DTR on |
| FF 02 | DCD off, RI on | Not used |
| FF 03 | DCD on, RI on | Not used |
| FF FF | Literal FF | Literal FF |

## Buffering
The ACIA receive register holds one byte. If RTS stays active and the register is not serviced, overrun can lose data. IP232 has no separate application receive FIFO in the analyzed backend; OS TCP buffers are separate and platform dependent. wifitcpser limits remote reads using its existing 4096-byte payload queue threshold. This is not a hard cap on all modem output. XOFF pauses output and remote reads; RTS is invisible to wifitcpser. Socket sendall completion means acceptance by the transport, not consumption by the C64. Blocking sendall can stall the session under prolonged backpressure; this patch does not redesign the socket event loop.

## Original defect and implementation
Previously update_dcd() wrote directly to the client socket, bypassing paced pending payload. S10 expiry could therefore put carrier loss before unread payload. The updated Throttle stores raw control events with offsets into the payload queue. It sends payload only up to the next event, escapes literal FF bytes, then sends the raw control event without escaping it. Subsequent payload (including NO CARRIER) follows. Controls are not charged serial baud pacing. The same ordering applies to carrier assertion. DCD debug messages distinguish queued from transmitted controls. Session initialization clears both queues; explicit proxy abort clears both queues and invalidates cached carrier state before recomputing it.

Normal EOF retains the existing S10 timer (default 14 = 1.4 seconds; 255 = indefinite). Expiry queues DCD loss after pending payload, then queues NO CARRIER, and keeps the VICE socket open. S10 is not a guarantee of physical drain. A remote write failure is logged and no longer immediately disables inbound reads; the receive side is allowed to reach EOF or an error. A peer that never closes may require explicit hangup. Receive errors are not guaranteed lossless. Explicit proxy ATH remains an abort operation.

## Comparison
| Property | VICE IP232 | Zimodem 4.0.3 | Ultimate 64 |
|---|---|---|---|
| RTS | Indirect TCP backpressure | Serial flow control | Internal ACIA handshake |
| Buffer | Host TCP + ACIA register | 4095-byte usable output ring + UART | 512-byte relay + 255-byte usable ACIA ring |
| Carrier | Ordered in-band event | GPIO; pending output considered, cleanup dependent | Internal handshake; EOF may precede ring drain |

The hardware comparison is from the preceding static source analysis, not a hardware test. No Zimodem or Ultimate-specific profile is added here.

## Debugging
Look for TCP EOF, S10 expired, IP232 DCD QUEUED, SERIAL TX, IP232 CONTROL TX and MODEM RESULT. MODEM RESULT means queued/generated, not necessarily transmitted. DCD QUEUED is not the C64-visible signal. Verify that CONTROL TX for FF 00 follows the final payload transmission and precedes NO CARRIER on the wire. VICE may still hold all of these in its socket buffer while RTS is inactive.

## Known limitations and tests
VICE's analyzed parser may lose a split FF escape marker; sending both bytes together reduces but does not eliminate TCP fragmentation. wifitcpser's inbound parser already preserves escape state across reads. Three regression tests cover payload/control/result ordering, multiple control events and split inbound escape. Run `python -m unittest -v test_ip232_order`. Test with actual VICE by pausing RTS during a large HTTP response, closing the remote server, polling status, then resuming RTS and checking payload integrity and carrier order. No actual VICE runtime test was performed. Source links are branch links, not pinned revisions; installed versions may differ.

## Source references
- [VICE rs232net.c](https://github.com/VICE-Team/svn-mirror/blob/main/vice/src/rs232drv/rs232net.c): getc, get_status, set_status.
- [VICE rs232.h](https://github.com/VICE-Team/svn-mirror/blob/main/vice/src/rs232drv/rs232.h): IP232 constants.
- [VICE aciacore.c](https://github.com/VICE-Team/svn-mirror/blob/main/vice/src/aciacore.c): handshake and receive alarm.
- [Zimodem](https://github.com/bozimmerman/Zimodem): zstream, serout, wificlientnode.
- [Ultimate modem](https://github.com/GideonZ/1541ultimate/blob/master/software/io/acia/modem.cc) and [ACIA](https://github.com/GideonZ/1541ultimate/blob/master/software/io/acia/acia.cc).

## Implementation reference for developers and coding agents

### Output queue invariants

- `Throttle.queue` contains unencoded serial payload bytes.
- `Throttle.controls` contains `(offset, wire_bytes)` entries. Each offset counts remaining unencoded payload bytes before that control event.
- `Throttle.pump()` must not send a payload batch across the next control offset. After removing a payload batch, subtract its length from every outstanding offset.
- Encode payload with `IP232.encode()` only at transmission time. Never encode a raw IP232 control event again.
- A control at offset zero is sent before subsequent payload. Control bytes do not consume the baud pacing budget, but `WiFiModem.flush()` still respects XOFF for the entire queue.
- `self.dcd` represents the last scheduled carrier state, not an acknowledgment from VICE.
- Preserve the ordering for both carrier assertion and carrier loss. Do not introduce a separate direct socket write for DCD.

### Normal remote EOF sequence

```text
remote_data(): recv() returns empty
    -> start_carrier_loss(): start S10 timer
    -> stop reading remote socket; continue pumping output
    -> check_carrier_loss(): timer expires
    -> hang_up(): close remote, enter command mode
    -> update_dcd(): append carrier-off event at current payload offset
    -> result("NO CARRIER"): append result after event (unless quiet)
    -> keep VICE TCP connection open
```

This sequence assumes AT&C1. AT&C0 forces carrier on and therefore does not generate a carrier-off transition at normal EOF. S10=0 permits immediate logical hangup; ordering is still preserved. S10=255 retains the existing indefinite carrier-loss wait. S10 starts at detected EOF, not after queue drain. With XOFF, queued output and carrier events wait for XON. RTS is not directly observable.

### Buffer and transport boundaries

```text
Remote TCP receive buffer
    -> wifitcpser payload queue (4096-byte remote-read threshold)
    -> IP232 encoder / ordered control events
    -> host TCP send and receive buffers
    -> VICE IP232 parser (RTS-dependent receive polling)
    -> ACIA receive register
    -> C64 software buffer
```

The 4096-byte threshold applies to remote payload reads, not total memory or the encoded wire stream. Literal FF bytes double in size on the wire. VICE's socket buffer capacity is not configured by this patch. Neither a drained Python queue nor a successful sendall establishes that the C64 has consumed the data. A blocked sendall can delay AT processing, timers and inbound DTR handling; a future nonblocking writer must retain partially sent wire bytes and their ordering.

### Reading IO logs

| Log marker | Meaning |
|---|---|
| TCP EOF | Remote receive stream ended (or receive error was handled as EOF) |
| S10 expired | Logical hangup is due, not proof of serial drain |
| IP232 DCD QUEUED | Carrier event scheduled behind existing payload |
| SERIAL TX | Payload handed to the local TCP transport |
| IP232 CONTROL TX | Raw carrier event handed to the transport |
| MODEM RESULT | Result generated, possibly still queued |
| TCP TX ERROR | Remote write failed; receive path remains eligible to read |

For AT&C1, check the wire ordering of the final payload, FF 00 and the result. Log generation order can differ from wire order. With RTS inactive, even a transmitted control may not yet be parsed by VICE. RI is supported by the analyzed VICE protocol but this patch does not implement RI generation in wifitcpser.

### Regression status

Rechecked against the supplied updated Python file: all three tests in `test_ip232_order.py` passed. These use an in-memory sink and cover literal FF escaping with carrier ordering, multiple control events, and fragmented inbound DTR escape decoding. They do not test real TCP backpressure, S10 expiry integration, physical serial hardware, or VICE runtime behavior.

### Follow-up work (not implemented)

1. Test actual VICE builds with RTS inactive and status polling, then resume reception and verify payload and carrier ordering.
2. Replace blocking serial socket writes with a bounded nonblocking wire queue if prolonged RTS pauses stall the event loop.
3. Verify the suspected split-escape issue against a pinned VICE revision; a persistent parser state is the appropriate candidate fix if reproduced.
4. Keep hardware modem profiles separate from transport selection. Zimodem and Ultimate 64 behavior are reference models, not selectable profiles in this patch.

## Change scope

This documentation update describes the existing Python patch; it does not modify the Python source or add new tests. The original source analysis used branch links rather than pinned commits, and hardware behavior remains unverified experimentally.
