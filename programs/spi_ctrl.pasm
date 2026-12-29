; SPI controller, modes 0-3 (-D CPOL=.. -D CPHA=..), MSB first, full duplex.
;   SCK = P9 (uo[1]), CS_n = P10 (uo[2]), MOSI = P11 (uo[3]), MISO = P16 (ui[4])
; SCK frequency = f_clk / (4 * CLKDIV)  (4 ticks per bit).
; Host protocol: push a header word = (number of bits - 1), then the data
; words, 8 bits each in bits [31:24]. Each received byte is pushed as a word
; with the byte in bits [7:0]. CS_n goes low for the whole frame.
.program spi_ctrl
.define CPOL 0
.define CPHA 0
.define CLKDIV 3
.define OUT_SCK  (CPOL ^ CPHA)          ; SCK level while data changes
.define IN_SCK   (1 - (CPOL ^ CPHA))    ; SCK level when data is sampled
.clkdiv CLKDIV
.side_set 2                      ; side bit 0 = SCK (P9), bit 1 = CS_n (P10)
.side_pins P9
.out_pins P11 1
.in_pins P16
.own P9-P11
.out_shift left autopull 8
.in_shift left autopush 8
.init_pins (0x400|(CPOL<<9)) 0xE00
.wrap_target
    pull block          side 2 | CPOL      ; idle: CS_n high, SCK at CPOL; header = bits - 1
    out x, 32           side CPOL [1]      ; CS_n low, SCK still idle (CS setup time)
bitloop:
    out pins, 1         side OUT_SCK [1]   ; CS_n low, put the bit
    in pins, 1          side IN_SCK        ; sample on the other edge
    jmp x--, bitloop    side IN_SCK
    nop                 side CPOL [1]      ; last edge back to idle level, then CS_n high
.wrap
