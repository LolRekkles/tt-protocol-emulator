; WS2812 / NeoPixel LED data, 800 kHz.   DATA = P12 (uo[4])
; 10 ticks per bit, CLKDIV 6 at 50 MHz = 120 ns ticks, 1.2 us per bit:
;   '1' = 840 ns high + 360 ns low,  '0' = 360 ns high + 840 ns low
; (datasheet: T1H 0.8 us, T1L 0.45 us, T0H 0.4 us, T0L 0.85 us, each +-150 ns).
; Host pushes one LED per word as GRB in bits [31:8]. The line stays low while
; the FIFO is empty, which latches the LEDs after 50 us.
.program ws2812
.define CLKDIV 6
.clkdiv CLKDIV
.side_set 1
.side_pins P12
.own P12
.out_shift left autopull 24
.init_pins 0 0x1000
.wrap_target
bitloop:
    out x, 1             side 0 [2]   ; 3 ticks low (and wait here for data)
    jmp !x, do_zero      side 1 [2]   ; 3 ticks high
do_one:
    jmp bitloop          side 1 [3]   ; 4 more ticks high for a '1'
do_zero:
    nop                  side 0 [3]   ; 4 ticks low for a '0'
.wrap
