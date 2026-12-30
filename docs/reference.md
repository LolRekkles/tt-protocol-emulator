# Protocol Emulator: programmer's reference

The chip has three independent programmable I/O engines (the RTL is
parameterised from one to four engines). Each engine runs a
small program (up to 32 16-bit instructions) that drives and samples pins with
clock-cycle timing, so serial protocols are firmware instead of fixed logic.
A host (microcontroller or PC adapter) loads programs and moves data over a
4-wire SPI link.

```
            ui[0..2] SCK CS_n MOSI        uo[7] MISO
                    │                          ▲
              ┌─────▼──────────────────────────┴───┐
              │ SPI target ─► frame decoder ─► register bus
              └─────┬──────────┬───────────────┬───┘
                    │          │               │ global regs (ID, run mask,
              ┌─────▼───┐┌─────▼───┐           │  events, pins)
              │engine 0 ││engine 1 │ engine 2  │
              │ imem 32x16 latch SCM, TX/RX FIFO 4x32
              │ X Y ISR OSR, divider, 8 x LUT4 helper
              └────┬────┘└────┬────┘
                   └─ pin mux ┘   (highest engine owning a pin wins)
                              │
              2-flop synchroniser on every input
                              │
   P0..P7 = uio[0..7] (in/out)   P8..P14 = uo[0..6] (out)   P15..P19 = ui[3..7] (in)
```

## Pins

| Engine pin | Chip pin | Direction |
|---|---|---|
| P0–P7 | uio[0]–uio[7] | bidirectional (open-drain by toggling pindirs) |
| P8–P14 | uo[0]–uo[6] | output; reads back the driven value |
| P15–P19 | ui[3]–ui[7] | input only |
| — | ui[0], ui[1], ui[2], uo[7] | host SCK, CS_n, MOSI, MISO |

All 20 pins pass through a 2-flop synchroniser before an engine sees them, so
input reads are two clocks late.

## Clock

The layout is timed at 30 ns (33.3 MHz), the clock guaranteed in every corner
including slow (1.08 V, 125 °C). Laid out at 25 ns, the official build reached
37.3 MHz at the slow corner and 59 MHz at the typical corner (1.2 V, 25 °C), so
the extra period is margin for layout variation. The example programs' CLKDIV values
are for 50 MHz; pass `-D CLKDIV=...` to `pasm.py` for other clocks. At 33.3 MHz:

| Program | Defines at 33.3 MHz | Result |
|---|---|---|
| `uart_tx` | `CLKDIV=145` | 114943 baud (-0.2% from 115200) |
| `uart_rx`, `uart_rx_filtered` | `CLKDIV=36` | 115741 baud (+0.5%) |
| `i2c_ctrl`, 100 kHz | `CLKDIV=17 D=9` | 98 kHz |
| `i2c_ctrl`, 400 kHz | `CLKDIV=4 D=10` | 397 kHz |
| `ws2812` | `CLKDIV=4` | 1.2 us per bit, as at 50 MHz |
| `onewire` | `CLKDIV=34` | 1.02 us ticks. 33 is too fast: the reset pulse would be 477 us, under the 480 us minimum |
| `ps2_rx` | `CLKDIV=167` | 5 us ticks |
| `spi_ctrl`, `jtag`, `swd` | same dividers as at 50 MHz | clock = f_clk / (4 x CLKDIV): a third slower than at 50 MHz |
| `can` | none | no whole divider gives a standard CAN rate at 33.3 MHz. Run the chip at 30 MHz: `CLKDIV=6` is 500 kbit/s, 12 is 250, 24 is 125 |
| `usb_ls_host` | none | needs a multiple of 15 MHz: run the chip at 30 MHz with the default `CLKDIV=2` |
| `i2c_target` | `CLKDIV=1` (the default) | the bus controller sets the speed: 100 or 400 kHz |

## Host link (SPI mode 0, MSB first, SCK ≤ clk/8)

| Frame | Bytes on MOSI | Bytes on MISO |
|---|---|---|
| write | `{0,A[14:8]}` `A[7:0]` `D[31:24]` `D[23:16]` `D[15:8]` `D[7:0]` | `A5` … |
| read | `{1,A[14:8]}` `A[7:0]` turnaround `xx xx xx xx` | `A5` `--` `--` `D[31:24]` … `D[7:0]` |

The first MISO byte of every frame is the sync byte `0xA5`, which lets the
host check that the link works. Address bits `[14:8]` are the page (0 = global,
1+e = engine e) and `[7:0]` the register.

## Global registers (page 0)

| Addr | Name | Access | Meaning |
|---|---|---|---|
| 0x00 | ID | R | `0x50450001` |
| 0x01 | SCRATCH | RW | free for link tests |
| 0x02 | CAPS | R | `{VERSION=1, LUTs=8, FIFO depth=4, imem=32, engines}` |
| 0x03 | CTRL | RW | write: [2:0] run mask, [10:8] restart pulse per engine; read: run mask |
| 0x04 | ACTIVE | R | engines running and not asleep (the clock-gate status) |
| 0x05 | EVENTS | RW | 8 shared flags; write [7:0] set, [15:8] clear; set wins |
| 0x06 | PINS_IN | R | synchronised pin values |
| 0x07 | PIN_OUT | R | driven pin values |
| 0x08 | PIN_OE | R | pin output enables |

## Engine registers (page 1+e)

| Off | Name | Access | Fields |
|---|---|---|---|
| 0x00–0x1F | IMEM | W | instruction words |
| 0x20 | CLKDIV | RW | engine tick = clk / CLKDIV (1 = every clock) |
| 0x21 | EXECCTRL | RW | [4:0] wrap_bottom, [12:8] wrap_top, [20:16] start_pc, [28:24] jmp_pin source, [31] sleep_en |
| 0x22 | SHIFTCTRL | RW | [0] in right, [1] out right, [2] autopush, [3] autopull, [8:4] push threshold, [13:9] pull threshold (0 = 32), [15:14] side-set count, [16] side-set drives pindirs |
| 0x23 | PINCTRL | RW | [4:0] out base, [10:5] out count, [15:11] set base, [18:16] set count, [23:19] side base, [28:24] in base |
| 0x24 | PINMASK | RW | pins this engine owns (drives) |
| 0x25 | TIMEOUT | RW | WAIT timeout in ticks (0 = none) |
| 0x26 / 0x27 | X / Y | RW | scratch registers |
| 0x28 / 0x29 | ISR / OSR | R | shift registers |
| 0x2A | STATUS | R; write clears sticky | [2:0] TX level, [3] TX full, [4] TX empty, [10:8] RX level, [11] RX full, [12] RX empty, [16] run, [17] stalled, [18] timeout flag, [19] sleeping, [20] sticky timeout, [28:24] PC |
| 0x2B | TXFIFO | W | push a word for the program |
| 0x2C | RXFIFO | R | pop a word (0 if empty) |
| 0x2D / 0x2E | POUT / POE | RW | pin values / directions |
| 0x2F | DEBUG | R | divider, delay and shift counters |
| 0x30+k | LUTk | RW | `{sel[15:0], truth table[15:0]}`; each 4-bit sel nibble picks an input |
| 0x38+k | LUTk_CTRL | RW | `{pin[4:0], pin_en, tick_clk, registered}` |

`jmp_pin` sources: 0–19 pins, 20–27 LUT outputs, 28–31 events 0–3.
LUT inputs (sel nibble values): 0–5 in-window pins, 6 out-base pin, 7 side-base
pin, 8–15 registered LUT outputs L0–L7.

## Instruction set (16 bits)

`[15:13]` opcode, `[12:8]` side-set bits (top) + delay (rest), `[7:0]` operands.
Every instruction takes one tick plus its delay. An instruction that stalls
(blocking PULL on an empty FIFO, WAIT not met) still applies its side-set.

| Op | Mnemonic | Operands |
|---|---|---|
| 0 | `jmp cond, addr` | always, `!x`, `x--`, `!y`, `y--`, `pin`, `!osre`, `timeout` |
| 1 | `wait pol src idx` | src = `gpio`, `pin` (in-window), `evt` (optionally clearing), `lut` |
| 2 | `in src, n` | `pins x y null lut evts isr osr` |
| 3 | `out dst, n` | `pins x y null pindirs pc isr` |
| 4 | `push` / `pull` | `iffull` / `ifempty`, `block` / `noblock` |
| 5 | `mov dst, op src` | dst `pins x y pindirs timeout pc isr osr`; op none, `~`, `::` (bit reverse), `+1`; src `pins x y null lut status isr osr` |
| 6 | `evt op idx` | `set clr setwait waitclr` |
| 7 | `set dst, imm5` | `pins x y pindirs` |

### Energy features

* **Per-engine clock gate.** All engine state except the divider and the sleep
  flag (which have their own gate) sits behind one integrated clock gate (ICG) that is enabled only on
  cycles where something can change: an instruction executes, a delay counts
  down, the host writes, or the engine restarts. With CLKDIV = 217 (UART at
  115200 baud) the engine's flops are clocked on fewer than 1% of cycles.
* **Sleep-on-WAIT** (`.sleep` / EXECCTRL[31]). A WAIT whose condition is false
  puts the engine to sleep: the divider stops too, and only the wake comparator
  stays live. The engine wakes on the first clock its condition is true, so a
  receiver that waits for a start bit costs almost nothing while the line is idle.
* **Latch standard-cell memory.** Instruction memory and LUT tables are latches
  (not flip-flops), each 16/32-bit word behind its own clock gate that opens only
  when the host writes that word. They are never clocked while a program runs,
  and a resettable latch (27.2 µm²) is 44% smaller than a flop (49.0 µm²) in this library.
* **FIFO entries** are gated per entry, so a FIFO word is clocked only when it is
  written; the FIFO pointers are clocked only on a push, pop or clear.
* **Everything else that would be clocked for nothing** has its own gate, each
  enabled by the exact condition under which it can change: the LUTs' registered
  outputs (only when a bit would change), the LUT control bytes (latch memory),
  the divider and sleep flag (off while the engine is stopped or asleep), the
  host frame decoder (only on SPI byte and frame events) and the global
  registers. With no engine running, only the pin synchronisers and the SPI
  target (its synchronisers and shift register) see every clock.

## Assembler

```
python3 tools/pasm.py programs/uart_tx.pasm -o uart_tx.json [-D CLKDIV=25]
```

The output lists `(address, value)` register writes that load and configure an
engine (pin mask last, so the engine never drives pins with half a config).
`tools/drivers.py` has helpers that build TX-FIFO words for each example program.

| Program | Pins | What it does |
|---|---|---|
| `uart_tx.pasm` | TX P8 | 8N1, any baud (CLKDIV = f/2/baud) |
| `uart_rx.pasm` | RX P15 | 8N1, 8x oversampled, sleeps while idle, framing error sets event 7 |
| `uart_rx_filtered.pasm` | RX P15 | as above with a LUT 3-sample majority glitch filter |
| `spi_ctrl.pasm` | SCK P9, CS P10, MOSI P11, MISO P16 | SPI controller, modes 0–3 (`-D CPOL= -D CPHA=`) |
| `i2c_ctrl.pasm` | SDA P0, SCL P1 | I2C controller, 100/400 kHz, clock stretching, bus timeout |
| `ws2812.pasm` | DIN P12 | WS2812 / NeoPixel LED strip |
| `quadrature.pasm` | A P17, B P18 | quadrature decoder (LUT state machine), count in X |
| `i2c_target.pasm` | SDA P2, SCL P3 | I2C target: matches its 7-bit address and ACKs alone, then one FIFO word per byte with clock stretching |
| `spi_target.pasm` | SCK P17, CS P18, MOSI P19, MISO P13 | SPI target (peripheral) |
| `jtag.pasm` | TCK P12, TMS P13, TDI P14, TDO P15 | JTAG (IEEE 1149.1) scan of any length: host sends TMS/TDI pairs, gets TDO back |
| `swd.pasm` | SWDIO P2, SWCLK P3 | Arm SWD: driven and read phases with turnaround; host builds requests and checks ACK/parity |
| `onewire.pasm` | DQ P4 (pull-up) | 1-Wire: reset/presence and byte read/write slots at standard speed |
| `ps2_rx.pasm` | CLK P5, DATA P6 (pull-ups) | PS/2 keyboard/mouse receiver, sleeps while idle, drops a cut-short frame on timeout |
| `can.pasm` | TXD P10, RXD P17 (transceiver) | CAN 2.0A transmitter with bitwise arbitration: stops on lost arbitration or bit error, reads back the ACK |
| `usb_ls_host.pasm` | D+ P6, D- P7 (15 kΩ pull-downs) | low-speed USB host: sends packets, receives the reply with clock recovery, ACKs data by itself. 30 MHz clock |
