; UART receiver, 8N1, LSB first.   RX = P15 (ui[3])
; Eight engine ticks per bit, so CLKDIV = f_clk / (8 * baud).
; 50 MHz: 115200 -> 54 (-0.47%), 9600 -> 651, 1 Mbaud -> 6 (+4%: use 625 kbaud -> 10).
; Each received byte is pushed as a word with the byte in bits [31:24].
; A bad stop bit (framing error or break) sets event flag 7 and waits for idle.
; With .sleep the engine sleeps until the start bit edge and wakes exactly on it.
.program uart_rx
.define CLKDIV 54
.define RXPIN 15
.clkdiv CLKDIV
.in_pins RXPIN
.jmp_pin RXPIN
.in_shift right autopush 8
.sleep
    wait 1 pin 0                 ; first wait for an idle (high) line
.wrap_target
start:
    wait 0 pin 0                 ; start bit
    set x, 7           [10]      ; to the middle of bit 0 (12 ticks = 1.5 bits)
bitloop:
    in pins, 1                   ; sample
    jmp x--, bitloop   [6]       ; 8 ticks per bit
    jmp pin, start               ; stop bit ok -> next byte (autopush already pushed)
    evt set 7                    ; framing error / break
    wait 1 pin 0                 ; wait for the line to go idle
.wrap
