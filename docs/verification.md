# Verification, and how this design was made

## How it was made (AI use)

The project owner chose the architecture together with an AI assistant
(Claude, by Anthropic): a multi-engine programmable I/O design with a SPI host
link, sized for 8x4 tiles. The owner wrote the first part of the UART
transmitter warm-up (`src/uart_tx.v`) while learning Verilog. With the
deadline close, the owner then asked the assistant to build the rest. **The
assistant wrote the RTL, assembler, Python model, example programs, bus
models, tests, energy flow and these documents.** The owner set the goals,
reviewed the results and owns the submission.

Because of that, the verification below does not lean on one author's reading
of one document. The RTL is checked against an independently structured
cycle-level model, and the chip-level tests check pins against bus models
written from the protocol specifications, not from the RTL.

## What is checked

| Check | What it covers | Where |
|---|---|---|
| Verilator `-Wall` lint | whole chip, no waivers except deliberate latches and the latches' async reset | `test.sh lint`; LibreLane linter |
| Yosys `check` | no unintended latches, no multiple drivers (same check LibreLane runs) | LibreLane synthesis |
| Random differential test | `pe_engine` RTL against `tools/pe_model.py`, compared **every clock**: PC, X, Y, ISR, OSR, shift counts, delay, pins, directions, timeout and sleep state, FIFO levels, event outputs, RX data. Random programs, configurations, pin inputs, events and host FIFO traffic | `test/unit/tb_engine_diff.py` |
| Chip-level protocol tests (36) | full chip driven only through its pins; host link at slow and fast SCK; UART TX/RX at 115200 and 1 Mbaud, framing error, LUT glitch filter; SPI controller modes 0–3; SPI target; I2C at 100 and 400 kHz with clock stretching, NACK and stuck-bus timeout, with t_LOW/t_HIGH checked against the I2C spec minimums; WS2812 bit timing against the datasheet; quadrature decoding both directions; JTAG IDCODE and BYPASS scans; SWD DPIDR read, power-up request, parity error and line reset; 1-Wire reset/presence (and absence), READ ROM with CRC and a temperature read, with slot timing checked; PS/2 frames with a parity error and a cut-short frame; CAN with ACK, lost arbitration against another node, retry and no ACK; an I2C target at 100 and 400 kHz timing (other addresses ignored, repeated START, STOP in mid-byte), and the chip's own I2C controller and target talking to each other; a low-speed USB keyboard enumerated and polled, with NAK, STALL, a lost ACK, a damaged packet and no device, at three device clock speeds; two and three engines at once; sleep until start bit; the board driver `host/protoemu.py` loading and running a program | `test/unit/tb_chip.py` |
| Bus models | UART receiver and transmitter, SPI device (all 4 modes, checks CS/SCK idle levels), I2C target (address match, ACK/NACK, stretching, timing minimums), JTAG TAP (IEEE 1149.1 state machine), SWD debug port (ADIv5 request/ACK/parity, flags bus contention), DS18B20-like 1-Wire sensor (CRC-8), PS/2 keyboard (open-collector clock, odd parity), CAN bus (wired-AND with other nodes that arbitrate, destuff, check CRC-15 and ACK), I2C controller (checks setup times and that SDA holds still while SCL is high), low-speed USB keyboard (own clock up to 1.5% off, CRC5/CRC16, data toggles, checks bit timing, EOP width and turnaround), written from the protocol specs | `test/models/` |
| Formal proofs | FIFO data integrity, engine safety for every program, clock gating changes nothing (see below) | `test/formal/` |
| Playground | the browser's assembler against `tools/pasm.py` on every program, its engine against `tools/pe_model.py` on random programs every clock, and every demo end to end at 33.3 MHz (30 MHz for USB), with bit times measured on the pins | `test/unit/test_playground.py` |
| Top-level tests | host link, UART TX, SPI controller and UART RX, on RTL and on the gate-level netlist (three engines) | `test/test.py` |
| Gate-level simulation | the finished layout's netlist, and synthesised netlists of the gated and ungated designs, run the power scenarios at 33.3 MHz; these check the data sent and received, including I2C, UART and WS2812 at the same time | `test/power/` |

### How much was run

* Random differential test on the final engine RTL: **20,400 random
  programs**, 400 clocks each (seeds 201–204 × 5,100), all matching the model
  on every clock. The same count (seeds 101–106) also passed on the first
  clock-gated version. The engine module did not change when the chip went
  from two engines to three.
* Full chip suite (36 tests) and top-level tests (4) pass on the final RTL.
  The bench runs at 50 MHz; UART RX, 1-Wire and PS/2 are also run with their
  33.3 MHz dividers and CAN with its 30 MHz divider. JTAG, SWD and CAN are also
  run with transfers that exactly fill 32-bit FIFO words.
* Energy scenarios: 12 gate-level simulations (3 netlists × 4 scenarios), all
  passing their own data checks.
* Layout (three engines, 30 ns clock), GitHub build: the flow completes with
  setup and hold met in all three corners. The slow corner (1.08 V / 125 °C)
  reaches 38.0 MHz against the 33.3 MHz target, and the worst hold slack is
  0.37 ns (fast corner, 1.32 V / -40 °C). LVS, Magic DRC and antenna checks are
  clean, the gate-level tests pass on the routed netlist, and the Tiny Tapeout
  precheck passes, including KLayout DRC with the SG13CMOS5L rules. 47.7%
  utilisation. The flow also reports max-slew warnings (384 pins, slow corner)
  and max-capacitance warnings (34 pins), which it does not treat as errors.
* Three engines needed timing-driven placement, timing repair after global
  routing, a placement density of 60% and a larger hold-repair margin
  (`src/config.json`). A build without the repair settings reached only 31.3
  MHz at the slow corner. With them but at 45% density, builds met setup and
  missed hold after detailed routing. At 60% density with the default hold
  margin the layout passed at 41.5 MHz, but with only 0.0001 ns of hold slack;
  the larger margin gives up some speed for safety.
* A variant with a registered instruction fetch was also built and tested. It
  was no faster (37.5 MHz) and missed hold, so the chip uses the plain design.
* Two engines at 30 ns also passed every check in the official build (36.7
  MHz at the slow corner). At 25 ns, a local build passed, but the GitHub
  build, which uses a newer IHP PDK, missed setup at the slow corner. That is
  why the clock target is 30 ns.

### Bugs the tests found

The differential test found two real RTL bugs during development. The FIFOs
were popped or pushed on stalled or delayed cycles, and the OSR shift counter
overflowed (32 + 32 wrapped in 6 bits). It also found unreset LUT tables
leaving X values in simulation. The chip tests found program and model
errors: a glitch filter reading the wrong LUT, I2C dividers off the spec, and
WS2812 timing outside the datasheet.

### Checking the checker

A test that cannot fail proves nothing. After adding clock gating, the
delay-countdown term was deliberately removed from the engine's clock-gate
enable. The differential test failed on the first affected cycle
(`dly: rtl=0x1 model=0x0`), so the comparison really does see gated-clock
mistakes. The same was done for the second round of gates: masking one LUT
from its state-flop gate enable failed within 1.2 µs (a pin mismatch), and
dropping the "divider not zero" term from the divider's gate failed on cycle
57 of the first case. Each original was restored and re-tested.

Each new protocol test was also checked against a broken program: a JTAG
program that drops TDO reads IDCODE 0; an SWD program that never releases
SWDIO is caught by the target's contention check; a 1-Wire reset pulse
shortened to about 320 µs, or to 477 µs by using divider 33 at 33.3 MHz, gets
no presence pulse; a PS/2 receiver without its
in-frame timeout never resynchronises after a cut-short frame; and a CAN
program whose comparison LUT is stuck at 0 never notices lost arbitration.

The I2C target was run with its address check removed, without giving up on
START/STOP, without data setup time and without holding SCL; the USB host with an
ACK never sent, always sent and sent late, with a short end of packet, and without
clock recovery. All nine were caught.

## Formal proofs

`test/formal/run.sh` proves four things with Yosys' SAT solver, in about 12 seconds.
They hold for every state and input, not for a sample:

1. **FIFO** (`fifo_props.v`): every word accepted comes out exactly once, in order and
   unchanged, for any pattern of pushes, pops and clears.
2. **Engine** (`engine_props.v`): with an arbitrary program, configuration, pins and
   host traffic, an engine never pushes into a full FIFO or pops an empty one; a
   stalled instruction changes no register; pins change only when an instruction
   executes or the host writes them; a sleeping engine wakes on the very clock its
   condition becomes true.
3. **Clock gating** (`gates.py`): for all 1,256 flip-flops behind the chip's 17 energy
   gates, whenever the gate is closed the flip-flop's next value equals its present
   one. Removing the gates would change nothing, so they save power and cost no
   behaviour.
4. **The lemma behind 3** (`icg_lemma.v`): a flip-flop behind the latch-and-AND clock
   gate behaves as one with an enable.

`test/formal/mutants.sh` plants eight bugs, one at a time, in copies of the RTL (such
as a FIFO that overflows, or a clock gate that forgets about restart) and requires
the right proof to reject each. All eight are rejected.

The proofs use the behavioural models of the clock gate and of the latch memories,
as the simulations do, and they assume reset is released synchronously. They say
nothing about whether an instruction does what the reference says: that is what the
model comparison and the protocol tests are for.

## Clock gating and latches: why they are safe here

* Each clock gate is the library's integrated clock-gating cell
  (`sg13cmos5l_lgcp_1`, latch + AND), so the gated clock cannot glitch.
  The enable only has to settle before the next rising edge.
* The latch memories are written only from host-interface registers
  (`reg_wdata`, address, write strobe), which hold steady for the whole write
  cycle. Write data changes once per 6-byte write frame (384 clocks or more
  apart at the fastest SCK), and the address changes no sooner than 64 clocks
  after a write. The latch's transparent phase is the
  high phase of its gated clock, so the latches see a stable value.
* FIFO entries are flip-flops (not latches) behind per-entry clock gates,
  because the RX FIFO's data input is combinational from the engine.
* In simulation each cell has an equivalent behavioural model; synthesis
  (`SYNTHESIS` defined) uses the library cells.

## Not done

* The proofs cover the properties listed above, not the whole instruction set. The
  comparison with the model is random, not exhaustive.
* No protocol has been run on real hardware. USB in particular is tested against a
  model, not against a real keyboard, and the pads are not certified USB drivers.
* The Python model and the RTL were written by the same author. The bus
  models check behaviour at the pins independently, but a shared
  misunderstanding of the engine's own ISA would not be caught.
* Only the typical corner was used for the power numbers.
