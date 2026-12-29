; JTAG host (IEEE 1149.1): drives TCK, TMS and TDI, samples TDO.
;   TCK = P12 (uo[4]), TMS = P13 (uo[5]), TDI = P14 (uo[6]), TDO = P15 (ui[3])
; TCK frequency = f_clk / (4 * CLKDIV); 4 ticks per TCK cycle, 2 low and 2 high.
; TMS/TDI change while TCK is low; TDO is sampled as TCK rises (it changed on
; the falling edge 2 ticks earlier, which covers the 2-clock input synchroniser
; for CLKDIV >= 2).
; Host protocol (drivers.jtag_words / drivers.jtag_tdo): push a header word =
; (number of TCK cycles - 1), then the cycles' (TMS, TDI) pairs, 16 per word,
; first cycle in bits [1:0] (bit 0 = TMS, bit 1 = TDI). The program pushes the
; TDO bits, 32 per word, first bit lowest, then one last word with the
; remaining bits in its top bits.
.program jtag
.define CLKDIV 2
.clkdiv CLKDIV
.side_set 1                      ; side bit 0 = TCK (P12)
.side_pins P12
.out_pins P13 2                  ; TMS, TDI
.in_pins P15                     ; TDO
.own P12-P14
.out_shift right autopull 32
.in_shift right autopush 32
.init_pins 0 0
.wrap_target
    pull block          side 0      ; header = cycles - 1
    out x, 32           side 0
cycle:
    out pins, 2         side 0 [1]  ; TCK low: present TMS and TDI
    in pins, 1          side 1      ; TCK rises: the device samples TMS/TDI, we sample TDO
    jmp x--, cycle      side 1
    push                side 0      ; the last, partial word
.wrap
