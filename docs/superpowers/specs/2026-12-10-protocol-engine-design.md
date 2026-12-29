# Protocol Engine ASIC — Design

Date: 2026-12-10 · Competition deadline: 2027-01-18 (Jane Street protocol emulator ASIC competition,
https://blog.janestreet.com/protocol-emulator-asic-competition/)

## Why we're building this

The owner's main goal is **learning**: to come out of this deeply understanding
UART, SPI and I2C, and how to design, verify and harden a real chip. Submitting
for the tape-out is a bonus, not the measure of success; not being selected is fine.

About the owner: **new to Verilog**, about **10–20 hours a week**, holidays included.

That shapes everything below:

- The architecture makes protocols *explicit*: every protocol is a short program
  the owner writes and can reason about bit by bit.
- The owner writes the core Verilog. Claude explains concepts first, writes the
  test models, reference model, assembler and scripts, and reviews the owner's RTL.
- **When learning pace and the deadline conflict, learning pace wins** (owner's
  choice). See "Deadline policy" for how we still try to enter.

## The competition, in short

- Build a chip that can be **reprogrammed after fabrication** to speak serial
  protocols, including ones it wasn't designed for. UART, SPI and I2C to start.
- Tiny Tapeout, IHP 130nm CMOS5L, **8x4 tiles** (~1 mm², roughly 32K standard
  cells of budget), 24 digital pins (8 in, 8 out, 8 bidirectional) plus `clk`, `rst_n`.
- Must pass the Tiny Tapeout flow and precheck. Gate-level sim strongly recommended.
- Submission: public repo with RTL, tests, passing GDS/precheck, architecture and
  ISA docs, assembler with example programs, and a verification write-up.
- Judged on flexibility (above all), protocols demonstrated, unique capabilities,
  and how it was built and verified. The write-up counts a lot. Area, power and
  speed are **not** scored (timing just has to close).

## Goals

1. A chip with several small, independent **protocol engines**, each running its
   own program from its own instruction memory.
2. Working, verified programs for **UART** (TX and RX), **SPI controller** (modes
   0–3) and **I2C controller** (100 and 400 kHz).
3. Two protocols running **at the same time** on different engines (e.g. UART + SPI).
4. A **per-engine LUT helper** (approach C3; see below). It is also how we
   demonstrate **a protocol the engine wasn't designed around** (candidates:
   Manchester / 1-Wire, WS2812 LED data, PS/2), proving the flexibility claim.
5. A Python **assembler**, a cycle-level **reference model**, and a loader for the
   Tiny Tapeout demo board.
6. A clean harden + precheck at 8x4, and gate-level sim of at least one protocol.
7. A write-up that explains the architecture, ISA, and verification clearly.

## Non-goals

- Optimising area, power or maximum clock speed beyond closing timing.
- Low-speed USB, 10 Mbit Ethernet, CAN.
- A full FPGA fabric with routing and place-and-route (approach C1/C2).
- SRAM macros. Instruction memory lives in flip-flops.

## Anti-goals (failure even if it technically "works")

- Claude writing the core RTL so the owner learns little.
- A design that only passes our own tests: each protocol must also pass a test
  against an **independent** bus model.
- `main` ever left in a state that can't harden. We harden early and often.

## Constraints

- Toolchain already working locally: LibreLane 3.1 via Nix, IHP CMOS5L PDK,
  cocotb 2.0.1 + Icarus 13, Tiny Tapeout precheck.
  Commands: `~/ttsetup/tt.sh --harden`, `~/ttsetup/test.sh [gl]`, `~/ttsetup/precheck.sh`.
- Clock target **50 MHz** (`CLOCK_PERIOD` 20 ns, current config). The demo board
  can supply up to 60 MHz.
- Pad and mux delay is ~10 ns round trip, so pin-level timing is only meaningful
  at the multi-cycle level. That's fine for the target protocol speeds.
- Flip-flops do not power up at 0. Everything resets on `rst_n`. When the design
  is deselected it loses state and programs must be reloaded.
- External pull-ups for I2C go on a Pmod and are documented.
- Use of AI tools must be described in the write-up.
- **Hardware (assumption, owner to correct):** no Tiny Tapeout demo board or FPGA
  is available before Jan 18. So the demo-board loader is tested only against
  simulation, and the write-up says so. If hardware turns up, add an FPGA
  prototype step in week 6.

## Approaches considered

| | Approach | Trade-off | Decision |
|---|---|---|---|
| A | One tiny bit-banging CPU | Simplest hardware; but each bit takes several instructions, so exact timing is hand-counted, no real concurrency, least original | Rejected |
| B | Several small protocol engines with one-cycle instructions, shift registers, clock dividers, pin-wait, FIFOs to the host | Exact timing, real concurrency, proven model (RP2040 PIO is the stated inspiration), finishable; less original on its own | Base of the design |
| C1 | FPGA fabric from the FABulous generator | Fast and proven, but a FABulous FPGA is already on a Tiny Tapeout IHP shuttle; learns the generator, not the FPGA | Rejected |
| C2 | Hand-built FPGA + own place-and-route | Most learning and most original; but needs our own PnR, ~hundreds of LUTs may not fit I2C, too risky | Rejected |
| **C3** | **B + a small fixed-wiring LUT helper per engine** | Engines run protocols; the helper adds per-cycle custom logic. Hand-built LUTs and config chain give real FPGA experience with no PnR needed. About a week of extra work | **Chosen by the owner** |

## Architecture

```
            ┌───────────────────────── chip (8x4 tiles) ──────────────────────────┐
 RP2350     │  Host SPI target ──► config regs / instruction memories / LUTs / FIFOs│
 (demo  ──► │   ui[0] SCK, ui[1] CS_n, ui[2] MOSI, uo[7] MISO                     │
 board)     │                                                                      │
            │   ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐               │
            │   │ Engine 0 │ │ Engine 1 │ │ Engine 2 │ │ Engine 3 │  (N = 2..4)   │
            │   │ 32 instr │ │          │ │          │ │          │               │
            │   │ X Y ISR  │ │          │ │          │ │          │               │
            │   │ OSR div  │ │          │ │          │ │          │               │
            │   │ TX/RX    │ │          │ │          │ │          │               │
            │   │ FIFOs    │ │          │ │          │ │          │               │
            │   │ LUT ×8   │ │ LUT ×8   │ │ LUT ×8   │ │ LUT ×8   │               │
            │   └────┬─────┘ └────┬─────┘ └────┬─────┘ └────┬─────┘               │
            │        └── shared event flags (inter-engine signalling) ─┘            │
            │                      │ pin mux (OR of outputs/OEs, priority on clash)│
            │   P0–P7 = uio[0..7] (bidir)  P8–P14 = uo[0..6] (out)  P15–P19 = ui[3..7] (in)
            └──────────────────────────────────────────────────────────────────────┘
```

### Pins (Claude's call)

- **Host interface:** 4 pins — `ui[0]` SCK, `ui[1]` CS_n, `ui[2]` MOSI, `uo[7]` MISO.
  This leaves 20 pins for protocols.
- **Protocol pin space** P0–P19 as in the diagram. Only P0–P7 (`uio`) can switch
  between input and output, so I2C (open-drain) and any bidirectional protocol
  must use P0–P7. Open-drain is done by driving 0 with output-enable, and
  releasing by turning output-enable off.
- All protocol inputs pass through a **2-flop synchroniser** before engines see them.
- Each engine addresses pins through **windows**: a base pin and count for OUT,
  for SET, for side-set, a base for IN, and a single JMP-pin. Windows wrap within P0–P19.
- If two engines drive the same pin, the higher-numbered engine wins (builder may
  pick another rule, but it must be documented).

### Host interface (Claude's call)

The RP2350 on the demo board talks to the chip over a byte-oriented **SPI target**
(mode 0, MSB first). SCK is asynchronous to `clk` and is synchronised, so host
SCK must stay ≤ `clk`/8 (6.25 MHz at 50 MHz). The synchroniser and edge detector
delay MISO by about 3 clocks, and that must fit in half an SCK period. The owner writes this block. Writing an SPI *target*
is itself SPI practice, from the receiving side.

Functions it must provide (exact command framing is left to the builder and must
be documented in `docs/`):

- write one instruction word into engine *n*'s instruction memory at address *a*
  (only while that engine is stopped)
- write engine configuration: clock divider, pin windows, wrap addresses, start PC,
  autopush/autopull thresholds, timeout value, LUT truth tables and input selects
- start / stop / restart any set of engines (restart = PC to start address, clear
  registers, clear FIFOs)
- push a word into an engine's TX FIFO; pop a word from its RX FIFO
- read status: FIFO levels and full/empty flags, engine running/stalled, event flags,
  current PC (for debugging)
- read back a chip ID / version word (sanity check for the loader)

### Engine

Execution model inspired by RP2040 PIO (credited in the write-up), with our own
encoding and additions.

- **Instruction memory:** 32 × 16-bit words per engine, in flip-flops.
- **Registers:** X, Y (32-bit scratch), OSR (output shift register, 32-bit),
  ISR (input shift register, 32-bit), each with a shift counter.
- **FIFOs:** TX (host → engine) and RX (engine → host), 4 × 32-bit each.
- **Clock divider:** 16-bit integer. The engine executes one instruction every
  `div` system clocks. 50 MHz / 434 ≈ 115 200 baud with 0.007% error, so integer
  is enough. A fractional divider is optional.
- **Timing rule:** every instruction takes exactly 1 engine tick plus its delay
  field, unless it stalls (WAIT, PULL on empty, PUSH on full).
- **Program wrap:** when PC reaches `wrap_top` it jumps to `wrap_bottom` at no cost.

Instruction set (16-bit). Exact bit encoding is left to the builder, as long as
it includes a **delay** field (cycles to idle after the instruction) and an
optional **side-set** field (drive up to 2 pins in the same cycle, which is what
makes SPI clock+data fit in one instruction):

| Instruction | Does |
|---|---|
| `JMP cond, addr` | Conditions: always, `!X`, `X--`, `!Y`, `Y--`, `X!=Y`, pin high, OSR not empty, **timeout**, **LUT output** |
| `WAIT pol, src, idx` | Stall until a pin / event flag / **LUT output** equals `pol`. **Ends early if the engine's timeout counter expires**, setting the timeout flag |
| `IN src, n` | Shift `n` bits from pins / X / Y / zeros / LUT outputs into ISR |
| `OUT dst, n` | Shift `n` bits out of OSR to pins / pindirs / X / Y / PC |
| `PUSH` / `PULL` | Move ISR → RX FIFO / TX FIFO → OSR, blocking or not |
| `MOV dst, src` | Copy with optional invert or bit-reverse (dst/src: pins, X, Y, ISR, OSR) |
| `SET dst, imm5` | Set pins / pindirs / X / Y to a 5-bit value |
| `EVT set/clr/wait, idx` | Shared event flags (8 total) for signalling between engines and to the host |

Autopush/autopull (shift threshold reached → push/pull automatically) is
included because it removes an instruction from every UART/SPI byte loop.

### LUT helper (C3)

- **8 LUT4s per engine.** Each LUT has a 16-bit truth table loaded by the host,
  and an optional output flip-flop (a config bit chooses registered or direct).
- **Fixed wiring, no routing fabric.** Each of a LUT's 4 inputs is picked by a
  small mux from a fixed list of about 16 signals: the engine's pin window inputs,
  its side-set/SET outputs, the other 7 LUT outputs (registered), the timeout flag
  and an event flag. Exact list left to the builder, documented.
- **Outputs go to:** the engine (`WAIT`/`JMP`/`IN` can read them) and, if
  enabled per LUT, a pin in the engine's OUT window (overriding the engine's
  value for that pin).
- **Configuration** is written through the host interface into a shift chain or
  addressed registers (builder's call), only while the engine is stopped.
- **Toolchain:** the assembler accepts `.lut n = <boolean expression of named
  inputs>` and computes the truth table. No place-and-route is needed.
- **Uses:** Manchester encode/decode, edge/glitch detection, parity, quadrature
  decode, I2C bus-free detection, inverting/combining pins in the same cycle.

### Our additions (what makes it ours)

1. **The LUT helper** above (C3).
2. **WAIT with timeout.** Each engine has a timeout counter, loaded from config
   or `MOV`. A WAIT that outlasts it falls through and sets a flag that
   `JMP timeout` tests. This gives clean I2C clock-stretch limits, UART break/idle
   detection and "no response" handling. PIO has no equivalent.
3. **Event flags** shared by all engines and visible to the host, for chaining
   engines (e.g. one engine generates a clock, another samples data).

### Area (estimate; check by synthesising early)

Per engine about 2.5–3.5K cells (512 flops of instruction memory and its read
mux, about 130 register flops, about 260 FIFO flops, decode), plus about
0.3–0.5K for its LUT helper (128 truth-table flops, input muxes). Host
interface about 1K. So **4 engines ≈ 13–17K cells**, inside the 8x4 budget.
Engine count is a Verilog parameter. Build with 2, synthesise, then go to 4 if
area and timing allow.

## Software

- **Assembler** (`tools/asm.py`, Python, written by Claude): text `.pasm` →
  16-bit words + engine config block (including LUT truth tables). Labels,
  `.wrap_target`/`.wrap`, `.side_set`, `.define`, `.lut`. Emits a Python/JSON
  blob the loaders consume.
- **Reference model** (`tools/model.py`, Claude): instruction-level simulator of
  one engine including its LUT helper, sharing the encoding table with the
  assembler. Used to unit-test programs and as the golden model in random RTL
  comparison.
- **Loaders:**
  - cocotb driver (bit-bangs the host SPI in simulation).
  - MicroPython script for the demo board's RP2350 (Tiny Tapeout's demo-board SDK;
    builder confirms which pins the RP2350 can drive).
- **Programs** (`programs/*.pasm`, written by the owner with Claude's help):
  uart_tx, uart_rx, spi_ctrl (modes 0–3), i2c_ctrl, plus the LUT-helper protocol demo.

## Verification plan

1. **Unit tests per instruction** (cocotb): each instruction's effect, timing and
   delay, side-set, stalls, wrap, timeout.
2. **LUT helper tests**: every truth table bit reachable, input selects, registered
   vs. direct, pin override.
3. **Model vs RTL** on randomly generated programs, LUT configs and inputs.
   Register/FIFO/pin traces must match cycle-for-cycle at the engine-tick level.
4. **Protocol tests against independent models**: a third-party cocotb UART/SPI/I2C
   model if one works with cocotb 2.0, else a small model Claude writes from the
   spec, **not** from our RTL. UART at 9600 and 115 200 (+1 Mbaud); SPI modes 0–3;
   I2C 100/400 kHz with start, stop, repeated start, ACK/NACK and clock stretching.
5. **Concurrency test**: UART and SPI on two engines at once.
6. **Gate-level sim** of a protocol smoke test after every harden.
7. **Precheck** before every merge to `main`.
8. Optional: SymbiYosys formal checks on FIFOs and the host interface.

## Who does what, and how the plan is written (Claude's call)

| Piece | Owner (writes) | Claude |
|---|---|---|
| Warm-up fixed-function UART TX | ✔ | Verilog basics + UART, writes its test |
| Host SPI target | ✔ | explains, tests, reviews |
| Engine core, pin mux, LUT helper | ✔ | explains each part before you start, tests, reviews |
| Assembler, reference model, loaders, scripts | review | ✔ |
| Protocol programs | ✔ (with help) | tests against independent models |
| Write-up | ✔ (own voice) | structure, diagrams, editing |

- The plan is followed **step by step by the owner working with Claude**. No
  agent writes the owner's RTL.
- **Test-first.** For each owner RTL task, Claude first fixes the module's
  ports and writes the cocotb tests. The owner's task then gives: what the module
  must do, its port list, a timing diagram where it helps, and the tests it must
  pass. It gives **no RTL code**. Claude reviews once the tests pass.
- Because the owner is new to Verilog, the first tasks are small and come with a
  short explanation (flops vs. wires, `always` blocks, FSMs, reset) before the
  owner writes anything.

## Deadline policy (owner's choice + Claude's proposal)

- Owner's choice: if the owner's RTL runs late, **learning pace wins over the
  deadline**. We don't cut corners or have Claude take over RTL to hit Jan 18.
- Claude's proposal: on **Jan 18 we still submit whatever is hardened, passing
  and documented by then** (e.g. 2 engines, UART + SPI), and keep building after.
  Missing Jan 18 entirely means no entry at all. So `main` always holds the most
  recent clean version, and the write-up is kept current from week 3 so there's
  something to submit.
- C3 cut-off: if I2C isn't passing by about **Jan 8**, the LUT helper is
  finished after the submission rather than before.
- Realistic expectation for a Verilog newcomer at 10–20 h/week: weeks 1–4 below
  are likely to run long. The table is a target, not a promise.

## Schedule (target)

| Week | Dates | Done when |
|---|---|---|
| 1 | Dec 10–16 | Verilog basics; top renamed `tt_um_lolrekkles_protoemu`; warm-up UART TX passes tests and hardens |
| 2 | Dec 17–23 | Host SPI target can write/read a test register. One engine: PC, instruction memory, JMP/SET/WAIT/delay/side-set, clock divider. Assembler + model run the same programs |
| 3 | Dec 24–30 | IN/OUT/shift registers, FIFOs, PUSH/PULL/autopush. UART TX+RX programs pass against an independent model. Write-up skeleton started |
| 4 | Dec 31–Jan 6 | 2 engines, pin mux, event flags, timeout. SPI modes 0–3 pass. UART+SPI concurrently. Harden + precheck |
| 5 | Jan 7–13 | I2C controller passes (C3 cut-off ~Jan 8). LUT helper + its protocol demo. Random model-vs-RTL tests. Try 4 engines. GL sim, precheck |
| 6 | Jan 14–18 | Write-up, docs, demo-board loader. Submit whatever is clean. Keep building afterwards |

## Competition requirements checklist

| Requirement (from the Jane Street post) | Where it's covered | Status |
|---|---|---|
| Reprogrammable after fab, incl. protocols it wasn't designed for | Engines + programs loaded over SPI; LUT helper demo (goal 4) | Planned |
| UART, SPI, I2C to start | Goal 2 | Planned |
| Standard settings: common baud rates, SPI modes 0–3, I2C 100/400 kHz | Verification plan item 4 | Planned |
| Concurrent protocols are a plus | Goal 3 | Planned |
| Controller **and target** roles are a plus | Not a goal (controllers only) | **Gap**: SPI/I2C target programs are an optional extra |
| IHP CMOS5L via Tiny Tapeout, ttihp-verilog-template | Repo is from the template, on CMOS5L | Done |
| 8x4 tiles max | `info.yaml` set to 8x4 | Done |
| Clean TT flow + precheck | Works locally today; every merge to `main` | Local flow done. **GitHub Actions status not yet checked** |
| Gate-level sim (strongly recommended) | Verification plan item 6 | Local GL sim works |
| Use `rst_n`; state lost on deselect; program loading is part of the design | Constraints; host interface | Planned |
| 24 digital pins only | Pin map | Planned |
| External parts on Pmods, documented | Constraints (I2C pull-ups) | Planned |
| Assembler / toolchain + example programs | Software section | Planned |
| Architecture + ISA docs, verification write-up | Goal 7; write-up kept current from week 3 | Planned |
| Describe AI use in the write-up | Constraints | Planned |
| Open source, **public repo at submission** | Apache-2.0 licence from template | **Check repo visibility before submitting** |
| Submit by **Jan 18, 2027** via the final form | Deadline policy | **At risk** by owner's choice; form not published yet, watch the post |

## Left to the builder

- Exact instruction bit encoding and config register map (must be documented).
- Host SPI command framing.
- LUT input-select list and how LUT config is written.
- FIFO depth beyond 4 if area allows; fractional divider.
- Pin-clash priority rule.
- Which "unseen" protocol the LUT helper demonstrates.
- Which third-party bus models to use, after checking cocotb 2.0 compatibility.

## Calls Claude made (owner should check)

- Host interface is a 4-pin SPI target (ui[0–2], uo[7]).
- 32-instruction memory per engine in flip-flops, no SRAM.
- LUT helper: 8 LUT4s per engine, fixed wiring, configured by host.
- WAIT-with-timeout and event flags as additional original features.
- 50 MHz clock target.
- Engine count parameterised, starting at 2, aiming for 4.
- Top module name `tt_um_lolrekkles_protoemu`.
- Test-first, step-by-step plan with no RTL in the owner's tasks.
- Submit whatever is clean on Jan 18 rather than skipping the competition.
- Assume no demo board / FPGA before Jan 18.
