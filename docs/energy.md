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

## Results

Whole-chip average power of the final three-engine chip at 33.3 MHz, the clock its
layout is checked at (typical corner, 1.2 V, 25 °C):

| Scenario | ungated (µW) | round 1 (µW) | final, synthesised (µW) | **final, real layout (µW)** |
|---|---|---|---|---|
| idle | 8364 | 1057 | 237 | **978** |
| uart_rx_idle | 8319 | 1047 | 236 | **977** |
| uart_rx | 8308 | 1064 | 280 | **1058** |
| uart_tx | 8316 | 1047 | 275 | **1057** |
| three | 8165 | 1283 | 582 | **1556** |

| Design | Synthesised cell area (µm²) |
|---|---|
| ungated | 527,774 |
| round 1 | 418,022 |
| final | 419,673 |

What the scenarios are:

* **idle**: out of reset, nothing loaded or running.
* **uart_rx_idle**: one engine runs the UART receiver with sleep-on-WAIT, line idle.
* **uart_rx**: one engine receives three back-to-back bytes at 115200 baud.
* **uart_tx**: one engine sends three bytes at 115200 baud from its FIFO.
* **three**: all three engines busy at once: an I2C controller at 98 kHz writing to a
  device, a UART sending at 115200 baud, and WS2812 lights.

What the numbers say:

* **The chip as laid out uses about 1 mW, and about 1.6 mW while speaking three
  protocols at once.** A UART byte costs about 92 nJ, whole chip included.
* **That is at least 87% less than the same design without clock gating when one or no
  engine is busy, and at least 80% less with all three busy.** "At least", because the
  ungated design was only synthesised: its figure leaves out the clock tree it would
  need, while the layout's figure includes one.
* A sleeping engine costs nothing measurable: 977 µW with a UART receiver waiting for a
  byte, 978 µW with nothing running.
* Comparing synthesised designs with each other, gating saves 97% (93% with three
  engines busy). That is the effect on the flip-flops, not on a finished chip.
* What remains is mostly the clock tree and its gates: 839 of the 978 µW at idle. The tree has to
  reach every clock gate, so most of it runs whether or not the gates are open. Any
  further saving would have to come from there.
* The second round of gating saves 78% of what round 1 left at idle, for no real change
  in area.

## How it was measured

`test/power/power.sh` runs the same measurement on four designs:

* **ungated**: the engine, FIFO and LUT RTL from commit `2cbbb83`: flip-flop
  memories with enable multiplexers, no clock gates, sleep-on-WAIT already
  present. The top level and host interface are from `8da620e`, which differs
  from `2cbbb83` only in loop variable names.
* **round 1** (`icg_scm`, commit `8da620e`): the engine clock gates, latch
  memories and FIFO entry gates.
* **final, synthesised** (`gated`): the current RTL, which adds the second round of gates.
* **final, real layout** (`layout`): the placed and routed netlist from the official
  build of this RTL, with its clock tree, hold buffers and extracted wiring.

For each design it

1. synthesises the three-engine chip with yosys to IHP `sg13cmos5l` cells (the layout
   is used as it is);
2. simulates the gate-level netlist with Icarus and the PDK cell models in each
   scenario. Each scenario sets the chip up over the host link, then dumps a
   VCD of only a measured window with no host traffic. The scenarios check
   what the chip sent and received, so a broken netlist cannot report a good number;
3. runs OpenSTA `report_power` on the VCD (every pin's activity comes from the
   simulation).

The simulation has no gate delays, so short glitches are not counted, and power in the
I/O pads is not included. The figures have not been checked on silicon.

An earlier version of this page gave 0.30-0.36 mW, for a two-engine chip at 50 MHz. Those
were synthesised figures without a clock tree, so they were too low for a real chip.

## Reproduce

```bash
test/power/power.sh --layout $PWD/runs/wokwi    # everything, with a finished layout (about 5 minutes on 8 cores)
```

```bash
test/power/power.sh idle uart_tx    # selected scenarios
```

Results are written to `test/power/results.md` and `results.json`; each run's
OpenSTA report is in `test/power/build/<design>/sim/<scenario>.power.txt`.
