# Plan 1 — Foundation and Host Link Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Special rule for this project:** tasks marked **Owner** are written by the project owner, who is learning Verilog. Claude does not write their RTL. Claude does the steps marked *(Claude)*: explanations, tests, reviews. No subagent writes owner RTL.

**Goal:** Rename the project, set up per-module testing, build a warm-up UART
transmitter all the way to GDS, then build the chip's host link: an SPI target
plus a register bus. At the end the RP2350 (or a cocotb test) can read a chip ID
and write/read a scratch register over SPI on the hardened chip.

**Architecture:** `spi_target` turns the host's SPI pins into bytes.
`host_regs` turns 5–6-byte frames into a simple register bus (`reg_addr`,
`reg_wdata`, `reg_we`, `reg_re`, `reg_rdata`). `sys_regs` is the first block on
that bus. Every later block (engines, LUT helpers) plugs into the same bus.

**Tech Stack:** Verilog-2005, cocotb 2.0.1 + Icarus 13 (via LibreLane's Nix
shell), pytest + `cocotb_tools.runner` for unit tests, Verilator lint,
LibreLane 3.1 + Tiny Tapeout precheck.

**Spec:** `docs/superpowers/specs/2026-12-10-protocol-engine-design.md`

**Series:** Plan 1 (this) → Plan 2 engine core + assembler + model → Plan 3
shift/FIFOs + UART programs → Plan 4 multi-engine, pin mux, events, timeout,
SPI and I2C → Plan 5 LUT helper → Plan 6 hardening, write-up, submission.
Each later plan is written when the previous one is done.

## Global Constraints

- Top module: `tt_um_lolrekkles_protoemu`. Tiles `8x4`. `clock_hz: 50000000`.
- Clock 50 MHz (`CLOCK_PERIOD` 20 ns in `src/config.json`, unchanged).
- Verilog-2005 in `src/*.v`, one module per file, file named after the module,
  `` `default_nettype none `` at the top of each file.
- **Synchronous, active-low reset** on `rst_n` everywhere. Every flop that
  matters gets a reset value (flops do not power up at 0).
- Host pins: `ui[0]` SCK, `ui[1]` CS_n, `ui[2]` MOSI, `uo[7]` MISO. SPI mode 0,
  MSB first. Host SCK ≤ `clk`/8.
- Every source file is listed in both `info.yaml` `source_files` and
  `test/Makefile` `PROJECT_SOURCES`.
- `main` must always harden. Work happens on branches; merge only after tests +
  harden + precheck pass.
- Commands: `~/ttsetup/test.sh` (top-level RTL), `~/ttsetup/test.sh gl`,
  `~/ttsetup/test.sh unit`, `~/ttsetup/test.sh lint` (the last two added in
  Task 1), `~/ttsetup/tt.sh --harden`, `~/ttsetup/precheck.sh`.

## Host frame format (fixed by this plan; Claude documents it in `docs/host_protocol.md`)

- **Write:** CS low → byte0 `{0, addr[6:0]}` → bytes 1–4 = data[31:24], [23:16],
  [15:8], [7:0] → CS high. The register is written when byte 4 arrives. A frame
  that ends early writes nothing. Bytes after byte 4 are ignored.
- **Read:** CS low → byte0 `{1, addr[6:0]}` → byte1 turnaround (host sends
  0x00) → bytes 2–5: chip returns data MSB first on MISO → CS high. The register
  is read (one `reg_re` pulse) when byte0 arrives.
- **MISO during byte0 is always 0xA5** (a sync byte, so the loader can tell the
  chip is there). MISO during the turnaround byte and any extra bytes is 0x00.
- Host waits ≥ 4 `clk` cycles (80 ns) after CS falls before the first SCK edge,
  and ≥ 4 `clk` cycles between CS rising and falling again.

## System register map (this plan)

| Addr | Name | Access | Value |
|---|---|---|---|
| 0x00 | `CHIP_ID` | RO | `32'h5045_0001` ("PE", version 1) |
| 0x01 | `SCRATCH` | RW | reset `32'h0000_0000` |
| other | — | — | reads return 0, writes ignored |

## Review Focus

1. **Host SCK at the maximum rate (clk/8)**: the MISO timing margin is
   smallest there, and the chip must still return correct bytes. → test
   `spi_max_rate` in Task 4.
2. **SCK not phase-aligned to `clk`** (a real RP2350 clock never is): bytes must
   still be received correctly. → test `spi_unaligned_clock` in Task 4.
3. **A host that dies mid-frame** (CS rises early): the next frame must still
   decode correctly. → test `aborted_frame_then_valid` in Task 6.
4. **`rst_n` pulsed in the middle of a frame**: the link must come back clean
   afterwards. → test `reset_mid_frame` in Task 6.
5. **Outputs X before or after reset in gate-level sim**: Tiny Tapeout pins must
   never be X after reset. → test `outputs_defined_after_reset` in Task 6
   (run in both RTL and GL).

---

### Task 1: Rename, unit-test runner, lint *(Claude)*

**Files:**
- Modify: `info.yaml` (top_module, clock_hz, pinout names for host pins, description)
- Modify: `src/project.v` (module name only; body stays the template adder for now)
- Modify: `test/tb.v` (instance module name)
- Modify: `test/Makefile` (nothing yet besides confirming `PROJECT_SOURCES = project.v`)
- Create: `test/unit/conftest.py`, `test/unit/runner.py`, `test/unit/test_smoke.py`, `test/unit/tb_smoke.py`, `test/unit/smoke_dff.v`
- Modify: `.github/workflows/test.yaml` (add a step that runs `pytest -v unit` in `test/`)
- Modify: `~/ttsetup/test.sh` (add `unit` and `lint` modes; outside the repo)

**Interfaces:**
- Produces: `run_unit(toplevel: str, sources: list[str], tb_module: str, parameters: dict | None = None, tag: str = "") -> None` in `test/unit/runner.py`.
  Builds `src/<sources>` (paths relative to `src/`, or absolute for test-only HDL) with Icarus into `test/unit/sim_build/<toplevel><tag>`, timescale `("1ns","1ps")`, waves on, and runs cocotb module `tb_module` from `test/unit/`. A failing cocotb test makes the pytest test fail.
- Produces: `~/ttsetup/test.sh unit [pytest args]` runs `pytest -v test/unit` in the Nix shell; `~/ttsetup/test.sh lint` runs `verilator --lint-only -Wall --top-module tt_um_lolrekkles_protoemu` on the files in `info.yaml` `source_files`.

- [ ] **Step 1:** `git switch -c plan1/foundation` from `design/protocol-engines`.
- [ ] **Step 2:** Rename the top module in `src/project.v`, `test/tb.v`, `info.yaml`. Set `clock_hz: 50000000`. Pinout names: `ui[0] HOST_SCK`, `ui[1] HOST_CS_N`, `ui[2] HOST_MOSI`, `uo[7] HOST_MISO`; the others stay as they are for now.
- [ ] **Step 3:** Run `~/ttsetup/test.sh`. Expected: `TESTS=1 PASS=1` (adder test still passes with the new name).
- [ ] **Step 4:** Write `smoke_dff.v` (a 1-bit flop with sync reset) + `tb_smoke.py` (`smoke_resets_and_captures`: after reset q==0; d=1 → after 1 clock q==1) + `test_smoke.py` calling `run_unit("smoke_dff", [abs path], "tb_smoke")`.
- [ ] **Step 5:** Implement `runner.py` and the `unit`/`lint` modes. Run `~/ttsetup/test.sh unit`. Expected: `1 passed`. Break the smoke test on purpose once and confirm pytest reports a failure, then restore it.
- [ ] **Step 6:** Run `~/ttsetup/test.sh lint`. Expected: exit 0, no warnings.
- [ ] **Step 7:** Commit: `git commit -m "Rename top to tt_um_lolrekkles_protoemu; add unit-test runner and lint"`.

---

### Task 2: Warm-up UART transmitter — **Owner** writes `uart_tx`

**Files:**
- Create *(Claude)*: `docs/learn/01-verilog-basics.md` (≤ 2 pages: wires vs. regs, `assign` vs. `always @(posedge clk)`, blocking vs. non-blocking, synchronous reset, counters, a 3-state FSM, common mistakes like latches and multiple drivers)
- Create *(Claude)*: `docs/learn/02-uart.md` (8N1 framing with a timing diagram, LSB first, baud ↔ clocks-per-bit, why the receiver samples mid-bit)
- Create *(Claude)*: `test/models/__init__.py`, `test/models/uart_model.py`
- Create *(Claude)*: `test/unit/tb_uart_tx.py`, `test/unit/test_uart_tx.py`
- Create **(Owner)**: `src/uart_tx.v`

**Interfaces:**
- Produces **(Owner)**, `src/uart_tx.v`:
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
  Behaviour: on a rising clock edge where `ready && valid`, take `data` and send
  start bit (0), data bits LSB first, stop bit (1), each exactly `CLKS_PER_BIT`
  clocks. `ready` is 0 from that edge until the stop bit has finished. `valid`
  while busy is ignored. `tx` is 1 in reset and when idle.
- Produces *(Claude)*, `test/models/uart_model.py`:
  `async def uart_receive(clk, get_line: Callable[[], int], clks_per_bit: int, timeout_clks: int = 100_000) -> int`.
  `get_line` returns the line's current bit (a function, because single bits of
  `uo_out` can't be passed as handles on Icarus). It checks the line each `clk`
  edge, waits for 1→0, samples each bit at its middle, raises
  `AssertionError("framing")` if the stop bit is 0, and returns the byte. It is
  written from the UART spec, not from `uart_tx.v`.

- [ ] **Step 1 *(Claude)*:** Write both learning docs. Owner reads them and asks questions before writing anything.
- [ ] **Step 2 *(Claude)*:** Write the failing tests in `tb_uart_tx.py` (clk 20 ns, `CLKS_PER_BIT` from the runner parameter):
  ```python
  @cocotb.test()
  async def idle_high_after_reset(dut):
      ...; assert dut.tx.value == 1 and dut.ready.value == 1

  @cocotb.test()
  async def sends_bytes(dut):          # for b in [0x55, 0xA5, 0x00, 0xFF, 0x80, 0x01]
      ...; assert await uart_receive(dut.clk, lambda: int(dut.tx.value), CPB) == b

  @cocotb.test()
  async def bit_timing_exact(dut):     # send 0x55: every edge after the start edge is exactly CPB clocks apart
      ...; assert all(gap == CPB for gap in gaps)  # 10 bits → 9 gaps of 1 bit

  @cocotb.test()
  async def busy_ignores_valid(dut):   # send 0x3C, then pulse valid with 0xC3 mid-frame
      ...; assert received == [0x3C]; assert dut.ready.value == 0 until stop bit ends

  @cocotb.test()
  async def back_to_back(dut):         # hold valid with the next byte as soon as ready
      ...; assert received == [0x12, 0x34, 0x56]; assert idle_gap_clks <= 2

  @cocotb.test()
  async def reset_mid_frame(dut):      # rst_n low during bit 3
      ...; assert dut.tx.value == 1 after the first clock edge with rst_n low; ready == 1 after release
  ```
  `test_uart_tx.py`: `test_uart_tx_fast` runs with `{"CLKS_PER_BIT": 8}`; `test_uart_tx_115200` runs only `sends_bytes` with `{"CLKS_PER_BIT": 434}` (via `testcase=`).
- [ ] **Step 3:** Run `~/ttsetup/test.sh unit -k uart_tx`. Expected: FAIL (module `uart_tx` not found).
- [ ] **Step 4 (Owner):** Write `src/uart_tx.v` to the interface above. Use a small FSM (IDLE / START / DATA / STOP or similar), a clock counter and a bit counter. Ask Claude about concepts, not code.
- [ ] **Step 5:** Run `~/ttsetup/test.sh unit -k uart_tx` until all pass. Open `test/unit/sim_build/uart_tx*/` waves in Surfer and look at one frame.
- [ ] **Step 6 *(Claude)*:** Review `uart_tx.v` with the owner: reset coverage, off-by-one in counters, latches, lint (`verilator --lint-only -Wall src/uart_tx.v`).
- [ ] **Step 7:** Commit: `git commit -m "Add warm-up uart_tx and its tests"`.

---

### Task 3: Warm-up UART to GDS — **Owner** wires it into the top

**Files:**
- Modify **(Owner)**: `src/project.v` (replace the adder: `uart_tx` with default `CLKS_PER_BIT=434`; `data = uio_in`, `valid = ui_in[3]`, `uo_out[0] = tx`, `uo_out[1] = ready`, all other outputs 0, `uio_oe = 0`)
- Modify *(Claude)*: `info.yaml` + `test/Makefile` (add `uart_tx.v`), `test/test.py` (new top-level test)

**Interfaces:**
- Consumes: `uart_tx` (Task 2), `uart_receive` (Task 2).

- [ ] **Step 1 *(Claude)*:** Replace `test/test.py` with `top_sends_uart_byte`: reset, set `uio_in = 0x4B`, pulse `ui_in[3]` for 1 clock, `assert await uart_receive(dut.clk, lambda: int(dut.uo_out.value) & 1, 434) == 0x4B`, and `int(dut.uo_out.value) >> 2 == 0`.
- [ ] **Step 2:** `~/ttsetup/test.sh`. Expected: FAIL (top still the adder).
- [ ] **Step 3 (Owner):** Wire `uart_tx` into `src/project.v`. Mark unused inputs in the `_unused` wire.
- [ ] **Step 4:** `~/ttsetup/test.sh` and `~/ttsetup/test.sh lint`. Expected: PASS, no lint warnings.
- [ ] **Step 5:** `~/ttsetup/tt.sh --harden` (background; about 1 h). Then `~/ttsetup/test.sh gl`. Expected: GL PASS.
- [ ] **Step 6 *(Claude)*:** Walk through `runs/wokwi/final/metrics.csv` with the owner: cell count, setup/hold slack at 50 MHz, and how this tiny design compares to the 8x4 budget. Record the numbers in `docs/learn/02-uart.md` under "What it cost in silicon".
- [ ] **Step 7:** Commit: `git commit -m "Wire warm-up UART TX into top; hardened"`.

---

### Task 4: Host SPI target — **Owner** writes `spi_target`

**Files:**
- Create *(Claude)*: `docs/learn/03-spi-and-synchronisers.md` (SPI modes 0–3 with diagrams, why async inputs need a 2-flop synchroniser, edge detection from synchronised samples, why SCK ≤ clk/8)
- Create *(Claude)*: `test/models/spi_host.py`, `test/unit/tb_spi_target.py`, `test/unit/test_spi_target.py`
- Create **(Owner)**: `src/spi_target.v`

**Interfaces:**
- Produces **(Owner)**, `src/spi_target.v`:
  ```verilog
  module spi_target (
      input  wire       clk,
      input  wire       rst_n,
      input  wire       sck,          // raw pins, asynchronous to clk
      input  wire       cs_n,
      input  wire       mosi,
      output wire       miso,         // 0 whenever CS is high
      output reg  [7:0] rx_byte,      // valid when rx_valid is 1
      output reg        rx_valid,     // 1-clock pulse per received byte
      output reg        frame_start,  // 1-clock pulse when (synchronised) cs_n falls
      output reg        frame_end,    // 1-clock pulse when (synchronised) cs_n rises
      input  wire [7:0] tx_byte       // sampled on the clock where frame_start or rx_valid is 1
  );
  ```
  Behaviour: 2-flop synchronise `sck`, `cs_n`, `mosi`. On a synchronised SCK
  rising edge while selected: shift `mosi` in (MSB first); after the 8th bit
  pulse `rx_valid` with the byte and, on that same clock, load `tx_byte` into
  the transmit shift register. Also load `tx_byte` on the `frame_start` clock.
  `miso` = MSB of the transmit shift register while selected. On a synchronised
  SCK falling edge, shift the transmit register left **only if the bit count is
  not 0** (so a freshly loaded byte isn't shifted before its MSB is sampled).
  CS high resets the bit count, so a partial byte is discarded.
- Produces *(Claude)*, `test/models/spi_host.py`:
  `class SpiHost(drive: Callable[[int, int, int], None], get_miso: Callable[[], int], half_period_ns: float, cs_setup_ns: float = 80)`
  (`drive(sck, cs_n, mosi)` sets the three pins; functions again so the same
  model works on `spi_target`'s own ports and on bits of the top's `ui_in`/`uo_out`), with
  `async def transfer(self, data: list[int]) -> list[int]` (one CS-low frame, mode 0, returns MISO bytes) and
  `async def partial(self, nbits: int, value: int)` (CS low, clock `nbits`, CS high).

- [ ] **Step 1 *(Claude)*:** Write the learning doc. Owner reads it.
- [ ] **Step 2 *(Claude)*:** Write the failing tests (clk 20 ns; default SCK half period 80 ns = clk/8):
  ```python
  async def receives_bytes(dut):      # transfer([0xA5,0x3C,0xFF,0x00]) → monitor sees rx bytes in that order, exactly 4 rx_valid pulses
  async def frame_pulses(dut):        # one transfer → exactly 1 frame_start then 1 frame_end
  async def transmits_tx_byte(dut):   # tb sets tx_byte = 0x80 before CS, and 0x80+k+1 after the k-th rx_valid → transfer of 4 bytes returns [0x80,0x81,0x82,0x83]
  async def cs_abort_mid_byte(dut):   # partial(3, 0b101) then transfer([0x5A]) → rx bytes == [0x5A]
  async def ignores_sck_when_cs_high(dut):  # toggle sck 16× with cs_n=1 → no rx_valid
  async def miso_low_when_idle(dut):  # cs_n=1 → miso == 0
  async def spi_max_rate(dut):        # half period exactly 80 ns, 16 random bytes both ways → all match
  async def spi_unaligned_clock(dut): # half period 87 ns, random start phase in 0–19 ns, 16 random bytes both ways → all match
  ```
- [ ] **Step 3:** `~/ttsetup/test.sh unit -k spi_target`. Expected: FAIL (no module).
- [ ] **Step 4 (Owner):** Write `src/spi_target.v`.
- [ ] **Step 5:** Run until all 8 pass. Look at `spi_unaligned_clock` waves: find the synchroniser delay between a pin edge and the detected edge.
- [ ] **Step 6 *(Claude)*:** Review: synchroniser on all three inputs, nothing clocked by `sck` directly, reset values, lint.
- [ ] **Step 7:** Commit: `git commit -m "Add spi_target host link layer"`.

---

### Task 5: Frame decoder — **Owner** writes `host_regs`

**Files:**
- Create *(Claude)*: `docs/host_protocol.md` (frame format and register map from this plan's header, with byte diagrams)
- Create *(Claude)*: `test/unit/tb_host_regs.py`, `test/unit/test_host_regs.py`
- Create **(Owner)**: `src/host_regs.v`

**Interfaces:**
- Consumes: the `spi_target` byte-side ports (Task 4); tests drive them directly.
- Produces **(Owner)**, `src/host_regs.v`:
  ```verilog
  module host_regs (
      input  wire        clk,
      input  wire        rst_n,
      input  wire [7:0]  rx_byte,
      input  wire        rx_valid,
      input  wire        frame_start,
      input  wire        frame_end,
      output wire [7:0]  tx_byte,     // next byte to send (see frame format)
      output reg  [6:0]  reg_addr,    // valid while reg_we or reg_re is 1
      output reg  [31:0] reg_wdata,
      output reg         reg_we,      // 1-clock pulse when write byte 4 arrives
      output reg         reg_re,      // 1-clock pulse when read byte0 arrives
      input  wire [31:0] reg_rdata    // combinational from the bus; captured on the reg_re clock
  );
  ```
  `tx_byte` must already hold the right value on each `frame_start`/`rx_valid`
  clock: 0xA5 for byte0, 0x00 for the turnaround, then the captured read data
  MSB first, then 0x00.
- Produces (bus contract for every later block): a bus slave decodes `reg_addr`,
  writes on `reg_we`, may treat `reg_re` as a "this register was read" pulse
  (e.g. FIFO pop in Plan 3), and drives `reg_rdata` combinationally from `reg_addr`.

- [ ] **Step 1 *(Claude)*:** Write `docs/host_protocol.md`.
- [ ] **Step 2 *(Claude)*:** Write the failing tests. A tb coroutine `send_frame(bytes)` pulses `frame_start`, then `rx_valid` per byte (3 idle clocks apart), then `frame_end`, recording `tx_byte` at each of those clocks. A tb bus model returns `0x1234_5678` for addr 5 and logs every `reg_we`/`reg_re`.
  ```python
  async def write_frame(dut):          # [0x01,0xDE,0xAD,0xBE,0xEF] → writes == [(0x01, 0xDEADBEEF)], and reg_we pulses within 2 clocks after the 5th rx_valid
  async def short_write_ignored(dut):  # [0x01,0xDE,0xAD,0xBE] → writes == []
  async def extra_bytes_ignored(dut):  # [0x02,1,2,3,4,0x99] → writes == [(0x02,0x01020304)]
  async def read_frame(dut):           # [0x85,0,0,0,0,0] → reads == [0x05]; tx_bytes == [0xA5,0x00,0x12,0x34,0x56,0x78]; writes == []
  async def back_to_back_frames(dut):  # write 0x01, write 0x02, read 0x85 → logs in that order
  async def frame_resets_state(dut):   # short write then full read → read still correct, no write
  ```
- [ ] **Step 3:** `~/ttsetup/test.sh unit -k host_regs`. Expected: FAIL.
- [ ] **Step 4 (Owner):** Write `src/host_regs.v` (a byte counter, a command register, a 32-bit assemble/read buffer).
- [ ] **Step 5:** Run until all 6 pass.
- [ ] **Step 6 *(Claude)*:** Review, lint.
- [ ] **Step 7:** Commit: `git commit -m "Add host_regs frame decoder and register bus"`.

---

### Task 6: Host link in the chip — **Owner** writes `sys_regs` and the top

**Files:**
- Create **(Owner)**: `src/sys_regs.v`
- Modify **(Owner)**: `src/project.v` (remove the warm-up UART; instantiate `spi_target` → `host_regs` → `sys_regs`; MISO on `uo_out[7]`; `uo_out[6:0] = 0`; `uio_out = 0`; `uio_oe = 0`)
- Modify *(Claude)*: `info.yaml` + `test/Makefile` source lists (`project.v spi_target.v host_regs.v sys_regs.v`; `uart_tx.v` stays in `src/` with its unit test but leaves the chip), `info.yaml` pinout + `docs/info.md` "How to test"
- Create *(Claude)*: `test/host.py`; replace `test/test.py`

**Interfaces:**
- Consumes: `spi_target` (Task 4), `host_regs` + bus contract (Task 5), `SpiHost` (Task 4).
- Produces **(Owner)**, `src/sys_regs.v`:
  ```verilog
  module sys_regs (
      input  wire        clk,
      input  wire        rst_n,
      input  wire [6:0]  reg_addr,
      input  wire [31:0] reg_wdata,
      input  wire        reg_we,
      input  wire        reg_re,
      output reg  [31:0] reg_rdata   // combinational: CHIP_ID, SCRATCH, else 0
  );
  ```
- Produces *(Claude)*, `test/host.py`: `class HostLink(dut)` with
  `async def write_reg(addr: int, value: int)`, `async def read_reg(addr: int) -> int`
  and `async def read_sync_byte() -> int`, built on `SpiHost` at SCK = clk/8 on
  `ui_in[0..2]` / `uo_out[7]`. This is the same API the demo-board loader will
  mirror in a later plan.

- [ ] **Step 1 *(Claude)*:** Write the failing top-level tests in `test/test.py`:
  ```python
  async def outputs_defined_after_reset(dut):  # after reset: uo_out, uio_out, uio_oe fully resolvable (no X/Z), uo_out[6:0]==0, uio_oe==0
  async def chip_id(dut):                      # read_reg(0x00) == 0x50450001
  async def sync_byte(dut):                    # read_sync_byte() == 0xA5
  async def scratch_rw(dut):                   # for v in [0xDEADBEEF, 0, 0xFFFFFFFF, 0xA5A55A5A]: write_reg(1,v); read_reg(1) == v
  async def unknown_addr_reads_zero(dut):      # read_reg(0x7F) == 0; write_reg(0x7F,1) then read_reg(1) unchanged
  async def aborted_frame_then_valid(dut):     # write_reg(1,0x11111111); 3-byte write frame to 1 then CS high; read_reg(1) == 0x11111111
  async def reset_mid_frame(dut):              # pulse rst_n low during byte 2 of a write; then read_reg(0) == 0x50450001, read_reg(1) == 0
  ```
- [ ] **Step 2:** `~/ttsetup/test.sh`. Expected: FAIL.
- [ ] **Step 3 (Owner):** Write `sys_regs.v` and the new top.
- [ ] **Step 4:** `~/ttsetup/test.sh`, `~/ttsetup/test.sh unit`, `~/ttsetup/test.sh lint`. Expected: all pass, no lint warnings.
- [ ] **Step 5:** Harden (`~/ttsetup/tt.sh --harden`), then `~/ttsetup/test.sh gl`. Expected: all 7 top-level tests PASS at gate level, timing met at 50 MHz.
- [ ] **Step 6:** `~/ttsetup/precheck.sh`. Expected: `Precheck passed`.
- [ ] **Step 7 *(Claude)*:** Review the whole branch with the owner. Note cell count and slack in `docs/learn/03-spi-and-synchronisers.md`.
- [ ] **Step 8:** Commit: `git commit -m "Host link: spi_target + host_regs + sys_regs in top; hardened, precheck clean"`.
- [ ] **Step 9:** Push the branch and check that GitHub Actions (test, gds, precheck, gl_test) pass. Merge to `main` only when they do (owner approves the merge).
