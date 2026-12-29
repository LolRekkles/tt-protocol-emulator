# 02 — UART

UART ("universal asynchronous receiver-transmitter") sends bytes over **one
wire** with **no clock wire**. Both sides just agree on the speed in advance.

## The frame (8N1)

"8N1" = 8 data bits, No parity, 1 stop bit. The line sits at **1 when idle**.

```
 idle  start  b0   b1   b2   b3   b4   b5   b6   b7  stop  idle
 ────┐      ┌────┬────┬────┬────┬────┬────┬────┬────┬──────────
     │  0   │ D0 │ D1 │ D2 │ D3 │ D4 │ D5 │ D6 │ D7 │  1
     └──────┴────┴────┴────┴────┴────┴────┴────┴────┘
     |<-1 bit->|
```

- **Start bit** = 0. The 1→0 edge tells the receiver "a byte begins now".
- **Data bits go LSB first:** bit 0 is sent first. Sending `0x4B` = `0100_1011`
  puts out 1,1,0,1,0,0,1,0.
- **Stop bit** = 1. It returns the line to idle and lets the receiver check the
  framing: if it sees 0 where the stop bit should be, the speeds don't match.
- 10 bit-times per byte in total.

## Baud rate → clocks per bit

The **baud rate** is bits per second. Our chip runs at 50 MHz, so:

```
CLKS_PER_BIT = 50_000_000 / 115_200 ≈ 434   (actual 115 207 baud, 0.007 % off)
```

Each bit must last **exactly** `CLKS_PER_BIT` clock cycles. Receivers tolerate
a few percent of error accumulated over the 10 bits, but we want ours exact.

## How a receiver reads it (what the test model does)

1. Wait for the line to fall 1→0 (start of start bit).
2. Wait **half** a bit, then check it's still 0 (a real start bit, not a glitch).
3. Every full bit-time after that, sample the line: that's b0, b1 … b7.
4. One more bit-time: the stop bit must be 1.

Sampling in the **middle** of each bit gives the most tolerance to speed
error and edge noise.

## Your module: `uart_tx`

Interface (fixed by the plan; the tests depend on it):

```verilog
module uart_tx #(parameter integer CLKS_PER_BIT = 434) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] data,
    input  wire       valid,
    output wire       ready,   // 1 when idle and able to accept a byte
    output reg        tx       // serial line, 1 when idle
);
```

The **valid/ready handshake** is how most hardware blocks pass data. A
transfer happens on a rising clock edge where *both* `valid` and `ready` are 1.
The sender holds `data` steady while `valid` is 1. `ready` says "I can take
it". Here, that means: on that edge, `uart_tx` copies `data` and starts the
frame. While it is busy sending, `ready` is 0 and `valid` is ignored.

Things to think about before you write it:

- What states does it go through? (Draw them on paper.)
- You need a counter for clocks within a bit, and one for which data bit you're on.
- Why must you **copy** `data` into your own register at the handshake,
  instead of reading the `data` input throughout the frame?
- What should `tx` be in each state?
- When exactly does `ready` go back to 1: when the stop bit *starts*, or when it *ends*?
  (The tests expect "after the stop bit has finished".)

## What the tests check

| Test | Checks |
|---|---|
| `idle_high_after_reset` | `tx` = 1 and `ready` = 1 after reset |
| `sends_bytes` | 0x55, 0xA5, 0x00, 0xFF, 0x80, 0x01 all arrive correctly at the model receiver |
| `bit_timing_exact` | every bit lasts exactly `CLKS_PER_BIT` clocks |
| `busy_ignores_valid` | a second `valid` mid-frame is ignored; `ready` stays 0 until the stop bit ends |
| `back_to_back` | 3 bytes in a row arrive, with at most 2 idle clocks between frames |
| `reset_mid_frame` | reset mid-byte puts `tx` back to 1 on the next clock edge |

Tests run at `CLKS_PER_BIT = 8` (fast) and once at 434 (real 115 200 baud).

## What it cost in silicon

*(Filled in after Task 3 hardens it.)*
