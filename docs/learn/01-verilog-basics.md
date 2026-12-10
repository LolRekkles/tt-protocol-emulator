# 01 — Verilog basics for this project

Verilog is not a program that runs line by line. It *describes hardware*: wires
and flip-flops that all exist at once and all work at the same time. The one
question to keep asking is **"is this a wire or a flip-flop?"**

## 1. Wires: logic with no memory

```verilog
wire a_and_b;
assign a_and_b = a & b;     // always equals a & b, instantly
```

`assign` connects a wire to some logic. Change `a` and `a_and_b` changes
straight away, with no clock. In the chip this becomes logic gates.

## 2. Flip-flops: memory that updates on the clock

```verilog
reg [7:0] count;

always @(posedge clk) begin
  if (!rst_n) count <= 8'd0;       // synchronous reset (our project rule)
  else        count <= count + 8'd1;
end
```

- `always @(posedge clk)`: everything inside happens **only at the rising
  edge of the clock**. In the chip, each `reg` assigned here becomes flip-flops.
- `<=` is a **non-blocking** assignment. All right-hand sides are read *first*,
  then all left-hand sides update together. So `a <= b; b <= a;` swaps them,
  like real flip-flops would. **Always use `<=` in clocked blocks.**
- **Reset:** flip-flops power up as random 0s and 1s. Every flop that matters
  gets a value when `rst_n` is 0. Ours is *synchronous*: reset is checked at
  the clock edge, like any other input.

> `reg` is a confusing name: it just means "assigned inside an `always`
> block". Whether it becomes a flip-flop depends on the block (next section).

## 3. Combinational `always @*` blocks

```verilog
reg [1:0] sel_out;
always @* begin
  case (sel)
    2'd0: sel_out = x;
    2'd1: sel_out = y;
    default: sel_out = 2'd0;
  endcase
end
```

`always @*` re-computes whenever an input changes. It's just wires written
in a more convenient form. Use `=` (blocking) here.

**The latch trap:** if some path through an `always @*` block doesn't assign
`sel_out` (e.g. a missing `default` or `else`), the tool has to *remember*
the old value and builds a **latch**. That's almost always a bug. Fix it by
giving every output a value on every path (a default at the top of the block
is the easy way). Verilator lint warns `LATCH`.

## 4. Counters: how hardware measures time

The chip has no `sleep()`. To wait N clocks, count:

```verilog
reg [9:0] timer;
wire timer_done = (timer == LIMIT - 1);

always @(posedge clk) begin
  if (!rst_n || timer_done) timer <= 10'd0;
  else                      timer <= timer + 10'd1;
end
```

`timer_done` is 1 for one clock every `LIMIT` clocks. Count carefully:
counting 0 … `LIMIT-1` is `LIMIT` clocks. **Off-by-one is the #1 bug in
timing logic.** The tests will catch it, and the waveform shows you why.

## 5. Finite state machines (FSMs)

Most control logic is "what step am I on?" plus "when do I move to the next
step?". Example: an LED that blinks 3 times, then pauses, forever.

```verilog
localparam S_ON = 2'd0, S_OFF = 2'd1, S_PAUSE = 2'd2;
reg [1:0] state;
reg [1:0] blinks;   // how many blinks done in this group

always @(posedge clk) begin
  if (!rst_n) begin
    state <= S_ON;
    blinks <= 2'd0;
  end else if (tick) begin              // `tick` = a counter's "done" pulse
    case (state)
      S_ON:    state <= S_OFF;
      S_OFF:   if (blinks == 2'd2) begin state <= S_PAUSE; blinks <= 2'd0; end
               else begin state <= S_ON; blinks <= blinks + 2'd1; end
      S_PAUSE: state <= S_ON;
      default: state <= S_ON;
    endcase
  end
end

assign led = (state == S_ON);
```

Patterns to copy:
- Name states with `localparam`.
- One clocked block updates the state (and counters that belong to it).
- Outputs are worked out from the state (here with `assign`).
- Always have a `default`.

## 6. Parameters

```verilog
module blinker #(parameter integer CLKS_PER_TICK = 50_000_000) ( ... );
```

A parameter is a constant chosen when the module is used. Tests build the same
module with a small value (fast simulation) and a real value.

## 7. Common mistakes (lint catches most of them)

| Mistake | Symptom | Fix |
|---|---|---|
| `=` in a clocked block | Weird ordering bugs | Use `<=` in `always @(posedge clk)` |
| Missing `else`/`default` in `always @*` | Latch (`LATCH` warning) | Default value at the top |
| Same `reg` assigned in two `always` blocks | Multiple drivers, sim ≠ chip | One block per signal |
| Width mismatch (`count + 1` on 3 bits vs 32-bit `1`) | `WIDTH` warning | Use sized constants: `3'd1` |
| Forgetting reset on a flop | X in simulation, random value on chip | Reset every flop that matters |
| Clocking a flop on a data signal (`@(posedge sck)`) | Timing chaos in a real chip | Only ever `@(posedge clk)`. Detect edges of other signals instead (lesson 03) |

## 8. How to check your work

```bash
~/ttsetup/test.sh unit -k uart_tx    # run that module's tests
~/ttsetup/test.sh lint               # lint the chip's files
verilator --lint-only -Wall src/uart_tx.v   # lint one file
```

Waveforms: open `test/unit/sim_build/<module>/*.fst` in VS Code with the
Surfer extension. Add `clk`, your state, your counters and outputs, and step
through clock by clock. This is how you debug hardware.
