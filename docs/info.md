## How it works

Protocol Emulator is three small programmable I/O engines on one chip. Each
engine runs a program of up to 32 16-bit instructions that drives and samples
pins with clock-cycle timing, so serial protocols (UART, SPI controller and
target, I2C with clock stretching, WS2812 LEDs, quadrature decoders...) are
firmware loaded at run time instead of fixed logic. Example programs also
cover JTAG, Arm SWD, 1-Wire, PS/2, an I2C target, a CAN transmitter with
bitwise arbitration and a low-speed USB host that acknowledges data by itself.
The three engines run at the same time and independently, each with its own
clock divider.

Each engine has two 32-bit scratch registers (X, Y), input and output shift
registers with automatic push/pull, 4-word TX and RX FIFOs to the host, up to
2 side-set pins per instruction, WAIT with timeout, 8 event flags shared by all
engines, and 8 four-input LUTs that can filter or decode pins before the
program sees them (for example a 3-sample majority filter or a quadrature
state machine).

The design is built to use little energy:

* each engine's state sits behind its own integrated clock gate, clocked only
  on cycles where an instruction executes, a delay counts down or the host
  writes to it;
* a WAIT can put its engine to sleep until the awaited pin, event or LUT
  output changes (the divider stops too);
* instruction memory and LUT tables are latch-based standard-cell memory,
  each word clock-gated and written only by the host, so it is never clocked
  while a program runs, and it is 44% smaller than flip-flops.

The host link is SPI mode 0 on `ui[0..2]` / `uo[7]`. A write frame is
`{0,A[14:8]} A[7:0] D3 D2 D1 D0`, a read frame is `{1,A[14:8]} A[7:0]`, one
turnaround byte, then 4 data bytes on MISO. The first MISO byte of every frame
is `0xA5`. The full register map, instruction set and example programs are in
`docs/reference.md` in the project repository.

Engine pin numbers: P0–P7 are `uio[0..7]` (bidirectional, open-drain capable),
P8–P14 are `uo[0..6]` (outputs), P15–P19 are `ui[3..7]` (inputs).

## How to test

1. Connect a microcontroller (for example the RP2040 on the Tiny Tapeout demo
   board) to the host link: SCK → `ui[0]`, CS_n → `ui[1]`, MOSI → `ui[2]`,
   MISO ← `uo[7]`. Keep SCK at or below clk/8.
2. Read register 0x0000: it must return `0x50450001`, and every frame's first
   MISO byte must be `0xA5`.
3. Assemble a program for the 33.3 MHz project clock, e.g.
   `python3 tools/pasm.py programs/uart_tx.pasm -D CLKDIV=145 -o uart_tx.json`
   (the programs default to 50 MHz values; CLKDIV = f_clk / (2 × baud) for UART TX and
   f_clk / (8 × baud) for UART RX; `docs/reference.md` lists the 33.3 MHz values for
   every program, and CAN and USB need a 30 MHz clock),
   and send each `(address, value)` write it lists to engine 0 (page 1:
   address `0x0100 + offset`).
4. Start the engine by writing `0x101` to CTRL (0x0003): run engine 0 and
   restart it.
5. Push bytes into engine 0's TX FIFO (address 0x012B). They come out of `uo[0]`
   as 8N1 at 114943 baud (-0.2%) with CLKDIV=145 at 33.3 MHz. Read STATUS (0x012A) for FIFO levels.

The other example programs (UART receiver, SPI controller/target, I2C
controller/target, JTAG, SWD, 1-Wire, PS/2, CAN, USB, WS2812, quadrature decoder)
load the same way into any engine. To see them run without hardware, open
`playground/index.html` from the project repository in a browser.

## External hardware

Whatever the program talks to: a USB-UART adapter for the UART programs,
an SPI flash or sensor, an I2C EEPROM (with pull-ups on P0/P1), a JTAG or SWD
target, a DS18B20 sensor (4.7 kΩ pull-up on P4), a PS/2 keyboard (a 5 V device:
bidirectional level shifters on P5/P6), a CAN transceiver (TXD P10, RXD P17), a low-speed
USB keyboard or mouse (D+ P6, D- P7, 15 kΩ pull-downs on both, 5 V supply for the
device), a WS2812 LED strip,
or a rotary encoder.
