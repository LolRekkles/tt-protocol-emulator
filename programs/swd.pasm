; SWD host (ARM Serial Wire Debug): a bit engine the host steers one phase at a time.
;   SWDIO = P2 (uio[2], bidirectional, pull-up), SWCLK = P3 (uio[3], output)
; SWCLK frequency = f_clk / (4 * CLKDIV); 4 ticks per cycle, 2 low and 2 high.
; Data changes while SWCLK is low and is sampled as it rises, in both directions.
; Host protocol (drivers.swd_*): every phase starts with a header word:
;   bit 0 = 1: drive, bits [31:1] = cycles - 1, then the bits, 32 per word, LSB first
;   bit 0 = 0: release SWDIO and read, bits [31:1] = cycles - 1; the program
;              pushes the sampled bits, 32 per word, then a last partial word
;              (remaining bits in its top bits)
; A read phase is also how the host leaves the line released for a turnaround.
.program swd
.define CLKDIV 2
.clkdiv CLKDIV
.side_set 1                      ; side bit 0 = SWCLK (P3)
.side_pins P3
.out_pins P2 1                   ; SWDIO
.set_pins P2 1
.in_pins P2
.own P2-P3
.out_shift right autopull 32
.in_shift right autopush 32
.init_pins 0 0x8                 ; SWCLK is an output, SWDIO starts released
.wrap_target
    pull block          side 0      ; header
    out x, 1            side 0
    jmp !x, read        side 0
    out x, 31           side 0
    set pindirs, 1      side 0
drive:
    out pins, 1         side 0 [1]  ; SWCLK low: next bit
    nop                 side 1
    jmp x--, drive      side 1
    jmp end             side 0
read:
    out x, 31           side 0
    set pindirs, 0      side 0
sample:
    nop                 side 0 [1]
    in pins, 1          side 1      ; SWCLK rises: sample SWDIO
    jmp x--, sample     side 1
    push                side 0
end:
    nop                 side 0
.wrap
