; SPI target (peripheral), mode 0, MSB first, 8-bit.
;   SCK = P17 (ui[5]), CS_n = P18 (ui[6]), MOSI = P19 (ui[7]), MISO = P13 (uo[5])
; Every received byte is pushed in bits [7:0]. Reply bytes come from the TX FIFO
; (byte in bits [31:24]); if it is empty the target replies 0x00.
; Inputs are synchronised and MISO changes ~4 clocks after SCK falls, so keep
; SCK <= f_clk / 16.
.program spi_target
.clkdiv 1
.in_pins P19                     ; in0 = MOSI
.out_pins P13 1
.own P13
.out_shift left noauto 8
.in_shift left autopush 8
.init_pins 0 0x2000
.wrap_target
    wait 0 gpio 18               ; CS_n low
byte:
    pull noblock                 ; next reply byte, or X (0) if none queued
bitloop:
    out pins, 1                  ; MISO
    wait 1 gpio 17               ; SCK rises: sample MOSI
    in pins, 1
    wait 0 gpio 17               ; SCK falls
    jmp !osre, bitloop
    jmp byte
.wrap
