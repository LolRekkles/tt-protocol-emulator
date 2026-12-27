; UART transmitter, 8N1, LSB first.   TX = P8 (uo[0])
; Two engine ticks per bit, so CLKDIV = f_clk / (2 * baud).
; 50 MHz: 115200 -> 217 (115207 baud, +0.006%), 9600 -> 2604, 1 Mbaud -> 25.
; Host: push one byte per word, in bits [7:0].
.program uart_tx
.define CLKDIV 217
.clkdiv CLKDIV
.set_pins P8 1
.out_pins P8 1
.own P8
.out_shift right noauto 8        ; OSR counts as empty after 8 bits (for jmp !osre)
.init_pins 0x100 0x100           ; TX idle high, output
.wrap_target
    pull block                   ; wait for a byte (line stays idle/stop = 1)
    set pins, 0        [1]       ; start bit (2 ticks)
bitloop:
    out pins, 1                  ; data bit, LSB first
    jmp !osre, bitloop           ; 2 ticks per bit
    set pins, 1        [1]       ; stop bit (2 ticks)
.wrap
