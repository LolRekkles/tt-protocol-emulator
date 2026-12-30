![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Protocol Emulator: three clock-gated programmable I/O engines

A Tiny Tapeout chip (IHP 130 nm, 8x4 tiles) for the Jane Street protocol
emulator ASIC competition. Three independent engines each run a small program
that drives and samples pins with clock-cycle timing, so UART, SPI (controller
and target, modes 0–3), I2C (100/400 kHz, clock stretching, bus timeout),
JTAG, Arm SWD, 1-Wire, PS/2, CAN with bitwise arbitration, WS2812 LEDs and
quadrature decoders are firmware, loaded at run time over a 4-wire SPI host link.

The design is optimised for **energy and area**:

* **per-engine integrated clock gates** clock an engine's state only on cycles
  where it can change;
* **sleep-on-WAIT** stops an engine, divider included, until the awaited pin,
  event or LUT output changes;
* **latch-based standard-cell memory** (each word behind its own clock gate)
  for the instruction memory and LUT tables, never clocked while a program runs;
* **per-entry clock gates** on the FIFOs.

Measured A/B against the same design without these (gate-level simulation of
the synthesised IHP netlists, OpenSTA power from the simulation activity):
**96% less power in every scenario (about 0.30–0.36 mW vs 8.5 mW at 50 MHz), about 31 nJ instead of 0.73 µJ per UART byte, and 20% less area.** Details in [docs/energy.md](docs/energy.md). (Measured with two engines, before the third was added; the third engine is gated the same way.)

## Documents

* [docs/info.md](docs/info.md): datasheet page (how it works, how to test)
* [docs/reference.md](docs/reference.md): host link, register map, instruction set, example programs
* [docs/energy.md](docs/energy.md): energy and area measurements and how to reproduce them
* [docs/verification.md](docs/verification.md): how the design was verified, and how it was made

## Layout

| Path | Contents |
|---|---|
| `src/` | RTL: `project.v` (top), `pe_engine.v`, `pe_lut8.v`, `pe_fifo.v`, `pe_scm.v`, `pe_icg.v`, `pe_host.v`, `pe_spi_target.v` |
| `tools/pasm.py` | assembler (`python3 tools/pasm.py programs/uart_tx.pasm -o out.json`) |
| `tools/pe_model.py` | cycle-accurate Python model of one engine |
| `tools/drivers.py` | host-side helpers for the example programs |
| `host/protoemu.py` | MicroPython/CPython driver for the demo board (tested against the RTL through cocotb) |
| `programs/` | example programs |
| `test/test.py` | top-level tests (RTL and gate level, run by CI) |
| `test/unit/` | full chip suite, random differential test, unit tests (`pytest test/unit`) |
| `test/models/` | bus and device models written from the protocol specs (UART, SPI, I2C, JTAG TAP, SWD DP, 1-Wire sensor, PS/2 keyboard, CAN bus) |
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

## About Tiny Tapeout

Tiny Tapeout is an educational project that makes it easier and cheaper than
ever to get digital and analog designs manufactured on a real chip. See
https://tinytapeout.com.
