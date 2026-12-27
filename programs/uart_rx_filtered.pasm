; UART receiver with a LUT glitch filter: the engine never looks at the raw
; RX pin, only at a 3-sample majority vote that the LUT helper computes every
; clock. Pulses of 1 clock on RX are ignored.   RX = P15 (ui[3])
.program uart_rx_filtered
.define CLKDIV 54
.clkdiv CLKDIV
.in_pins P15
.jmp_pin L0
.in_shift right autopush 8
.lut 0 = (in0 & l1) | (in0 & l2) | (l1 & l2)    ; majority of RX now, 1 and 2 clocks ago
.lut 1 = in0 registered                         ; RX delayed 1 clock
.lut 2 = l1 registered                          ; RX delayed 2 clocks
    wait 1 lut 0                 ; first wait for an idle (high) line
.wrap_target
start:
    wait 0 lut 0                 ; filtered start bit
    set x, 7           [10]
bitloop:
    in lut, 1                    ; filtered sample (LUT output 0)
    jmp x--, bitloop   [6]
    jmp pin, start               ; jmp pin = LUT output 0
    evt set 7
    wait 1 lut 0
.wrap
