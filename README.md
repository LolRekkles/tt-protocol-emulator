![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Protocol Emulator: a chip that learns new protocols after it is made

A Tiny Tapeout chip (IHP 130 nm, 8x4 tiles) for the Jane Street protocol
emulator ASIC competition. It has no UART, no SPI and no USB inside. It has three
small identical engines, each running a program of up to 32 instructions that
drives and samples pins with clock-cycle timing. The protocol is the program,
loaded over a 4-wire link at run time.

![The playground: three engines reading a thermometer over I2C, sending text and driving lights at the same time](docs/playground.jpg)

**Try it:** clone the repository and open `playground/index.html` in a browser.
Nothing to install. Change a program and watch the pins; point at any moment to see
which instruction each engine was on and who was driving the wire.

## Can it do protocols it was not designed for?

That is the question this design should be judged on, so here is the evidence.
The engine was finished on 27 December 2026 for UART, SPI, I2C, LED strips and
quadrature encoders. Everything below the line was added afterwards, **without
changing the engine's Verilog**:

| Protocol | Instructions | What the engine does by itself |
|---|---|---|
| UART TX / RX | 5 / 8 | framing, 8x oversampling, framing errors, sleeping while the line is idle |
| SPI controller / target | 6 / 8 | all four modes / mode 0 |
| I2C controller | 28 | 100 and 400 kHz, clock stretching, bus timeout |
| WS2812 LEDs | 4 | pulse-width coding |
| Quadrature decoder | 5 | counting in both directions, decoded by the LUTs |
| *added after the engine was finished* | | |
| JTAG | 6 | scans of any length |
| Arm SWD | 16 | driven and read phases with turnaround |
| 1-Wire | 23 | reset, presence, read and write slots |
| PS/2 | 18 | receiving, recovery from a cut-short frame |
| CAN 2.0A transmitter | 24 | bitwise arbitration, backing off at once when it loses |
| I2C target | 31 | matching its address, ACK, seeing START and STOP anywhere, clock stretching |
| **Low-speed USB host** | 31 | recovering the device's clock, end of packet, acknowledging data within the deadline |

You can check the claim: `git log -- src/pe_engine.v` ends on 27 December, and the
only RTL change since is one number, how many engines fit (three).

The USB program is the hardest test. A device's data must be acknowledged within
7.5 bit times (5 µs), which is less than one read over the host link takes, so no
amount of help from outside can do it. The engine decides for itself. In
simulation it enumerates a keyboard and reads its key presses, with the keyboard's
clock up to 1.5% fast or slow.

## What makes that possible

* **Three engines at once**, each with its own clock divider. They can run three
  protocols, or both ends of one: in one test, engine 1 is an I2C controller
  talking to engine 2, an I2C target, over wires outside the chip.
* **Eight small lookup tables per engine**, watching the pins on every clock. They
  spot things a program is too busy to look for: a START in the middle of a byte, a
  bus that does not match what we send, a USB end of packet.
* **WAIT with a timeout**, so "an edge, or the end of this bit, whichever comes
  first" is one instruction. That is how USB and PS/2 recover timing.
* **Side-set pins, autopush and autopull, event flags** shared by all engines.

It is also frugal. Engines are clocked only on cycles where something can
change, and a waiting engine sleeps. Simulating the real layout at 33.3 MHz gives about
1 mW, and 1.6 mW while speaking I2C, UART and WS2812 at once. The same design without
clock gating would use over 8 mW. See [docs/energy.md](docs/energy.md).

## How we know it works

* **Proofs, not only tests.** For *every* program that can be loaded, an engine never
  loses FIFO data and always wakes on time, and the energy-saving clock gates
  never change what the chip does. Eight bugs planted on purpose are all caught.
  See [`test/formal/`](test/formal).
* **20,400 random programs** ran on the Verilog and on a separately written model,
  compared on every clock.
* **36 chip-level tests** drive only the pins, against device models written from the
  protocol specifications.
* **A clean layout**: timing, DRC, LVS, gate-level simulation and the Tiny Tapeout
  precheck all pass at 33.3 MHz.

[docs/verification.md](docs/verification.md) has the details, the bugs that were
found, what has *not* been checked, and how AI was used to build this.

## What it cannot do

* Full-speed USB or 10 Mbit Ethernet: too fast for this clock and this host link.
* Be a USB *device*: the answer would have to come from the host processor in time.
* USB needs a 30 MHz clock, and so does CAN. CAN does not resynchronise inside a frame.
* The host processor still does the parts that are not urgent, such as CRCs and bit
  stuffing for CAN and USB.
* None of this has met real hardware yet. It is simulation, proofs and layout.

## Documents

* [docs/info.md](docs/info.md): datasheet page (how it works, how to test)
* [docs/reference.md](docs/reference.md): host link, register map, instruction set, example programs
* [docs/verification.md](docs/verification.md): how the design was verified, and how it was made
* [docs/energy.md](docs/energy.md): energy and area measurements and how to reproduce them

## Layout

| Path | Contents |
|---|---|
| `src/` | RTL: `project.v` (top), `pe_engine.v`, `pe_lut8.v`, `pe_fifo.v`, `pe_scm.v`, `pe_icg.v`, `pe_host.v`, `pe_spi_target.v` |
| `programs/` | the protocols |
| `playground/` | the browser playground |
| `tools/pasm.py` | assembler (`python3 tools/pasm.py programs/uart_tx.pasm -o out.json`) |
| `tools/pe_model.py` | cycle-accurate Python model of one engine |
| `tools/drivers.py` | host-side helpers for the example programs |
| `host/protoemu.py` | MicroPython/CPython driver for the demo board (tested against the RTL through cocotb) |
| `test/test.py` | top-level tests (RTL and gate level, run by CI) |
| `test/unit/` | full chip suite, random differential test, unit tests (`pytest test/unit`) |
| `test/formal/` | proofs, and the planted bugs that show they can fail |
| `test/models/` | bus and device models written from the protocol specs |
| `test/power/` | A/B energy measurement flow |

## Running the tests

```bash
cd test && make -B                 # top-level cocotb tests (Icarus)
```

```bash
cd test && pytest -v unit          # full suite: unit, chip-level and differential tests
```

```bash
DIFF_CASES=1000 DIFF_SEED=7 pytest -v unit -k engine   # more random programs
```

```bash
test/formal/run.sh && test/formal/mutants.sh   # proofs (needs Yosys), then the planted bugs
```

## About Tiny Tapeout

Tiny Tapeout is an educational project that makes it easier and cheaper than
ever to get digital and analog designs manufactured on a real chip. See
https://tinytapeout.com.
