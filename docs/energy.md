# Energy and area

## What was optimised

Tiny Tapeout designs are usually clocked flat out: every flip-flop sees every
clock edge whether or not its value changes, and flip-flop clock pins are most
of the dynamic power of a control-heavy design like this one. A protocol engine
is mostly waiting: a UART at 115200 baud from a 50 MHz clock does useful work
on 1 clock in 217. So this design spends most of its effort on not clocking
things.

| Technique | Where | Effect |
|---|---|---|
| Per-engine integrated clock gate | `pe_engine.v` (`u_cg`) | engine state clocked only when an instruction executes, a delay counts down, the host writes, or it restarts |
| Sleep-on-WAIT | `pe_engine.v` (`sleeping`) | a waiting engine stops its divider too; only the wake comparator stays live |
| Latch standard-cell memory | `pe_scm.v`, used for imem (32x16) and LUT tables (8x32) | 3,072 storage bits become latches (27.2 µm² vs 49.0 µm² for a flop), each word behind its own clock gate, clocked only when the host writes it |
| Per-entry FIFO clock gates | `pe_fifo.v` | a FIFO word is clocked only when written; no enable multiplexers |
| Gates on the remaining flops | LUT state and control, FIFO pointers, divider, host decoder, global registers | each clocked only when it can change; when no engine runs, only the pin synchronisers and the SPI target see every clock |

## How it was measured

`test/power/power.sh` runs the same measurement on three designs:

* **ungated**: the engine, FIFO and LUT RTL from commit `2cbbb83`: flip-flop
  memories with enable multiplexers, no clock gates, sleep-on-WAIT already
  present. The top level and host interface are from `8da620e`, which differs
  from `2cbbb83` only in loop variable names.
* **icg_scm**: round 1 (commit `8da620e`): the engine clock gates, latch
  memories and FIFO entry gates.
* **gated**: the current RTL, which adds the second round of gates.

For each design it

1. synthesises the 4-engine chip with yosys to IHP `sg13cmos5l` cells;
2. simulates the gate-level netlist with Icarus and the PDK cell models in four
   scenarios. Each scenario sets the chip up over the host link, then dumps a
   VCD of only a measured window with no host traffic. The scenarios check
   their own UART data, so a broken netlist cannot report a good number;
3. runs OpenSTA `report_power` on the VCD (typical corner, 1.2 V, 25 °C,
   50 MHz).

These are synthesised netlists without a clock tree or wire parasitics. A clock
tree would add buffers in front of every always-clocked flop, so it would add
more power to the ungated design than to the gated one; leaving it out makes
the comparison conservative.

## Results

Whole-chip average power at 50 MHz, typical corner, 4 engines on the die.
Energy per byte is whole-chip energy divided by the bytes moved in the window, at
115200 baud with one engine working and three loaded or idle.

| Scenario | ungated (µW) | icg_scm (µW) | gated (µW) | gated vs ungated | energy / byte (gated) |
|---|---|---|---|---|---|
| idle | 16522 | 1907 | 404 | 98% lower | — |
| uart_rx_idle | 16451 | 1892 | 402 | 98% lower | — |
| uart_rx | 16436 | 1912 | 464 | 97% lower | 40.1 nJ (ungated 1420.1 nJ) |
| uart_tx | 16445 | 1888 | 455 | 97% lower | 39.5 nJ (ungated 1427.4 nJ) |

| Design | Synthesised cell area (µm²) |
|---|---|
| ungated | 697,248 |
| icg_scm | 557,868 |
| gated | 548,327 |

What the scenarios are:

* **idle**: out of reset, nothing loaded or running.
* **uart_rx_idle**: engine 1 runs the UART receiver with sleep-on-WAIT, line idle.
  In the gated design the sleeping engine adds nothing measurable over idle
  (402 vs 404 µW).
* **uart_rx**: engine 1 receives three back-to-back bytes at 115200 baud.
* **uart_tx**: engine 0 sends three bytes at 115200 baud from its FIFO.

What the numbers say:

* Without gating the chip burns about 16.5 mW whatever it does. Every one of its
  ~3,000 flip-flops is clocked 50 million times a second. In this measurement
  (no wire parasitics) that flip-flop clocking is essentially all of its power.
* Round 1 (engine clock gates and latch memories) cuts that by 88% and makes the
  chip 20% smaller.
* Round 2 (gating everything else that can be gated) takes another 79% off what
  was left. The final design is **97–98% below the ungated one** in every scenario,
  so a UART byte costs **about 40 nJ instead of about 1.4 µJ** (35x less), and the
  chip is 21% smaller (548K vs 697K µm² of cells).
* What remains is mostly the always-on input synchronisers and the SPI host
  target, which must sample their pins every clock, plus leakage.

## Reproduce

```bash
test/power/power.sh                 # all scenarios, all three designs (30-60 minutes)
```

```bash
test/power/power.sh idle uart_tx    # selected scenarios
```

Results are written to `test/power/results.md` and `results.json`; each run's
OpenSTA report is in `test/power/build/<design>/sim/<scenario>.power.txt`.
