; 1-Wire master, standard speed (open drain on one pin, external pull-up).
;   DQ = P4 (uio[4])
; The engine ticks once a microsecond: CLKDIV = f_clk in MHz, rounded UP (50 at
; 50 MHz, 34 at 33.3 MHz; with 33 the reset pulse would be under the 480 us minimum).
; The line is only ever pulled low (pin direction = output, value 0) or released.
; Host protocol (drivers.onewire_*): one word per command.
;   0x0000_0001        reset: 482 us low, sample the presence pulse 70 us after
;                      release, 419 us recovery; pushes one word, bit 31 = 0 if a
;                      device answered
;   (~byte & 0xFF) << 1  touch one byte, LSB first; every slot is 71 us:
;                      5 us low, then held low (a written 0) or released (a 1, or
;                      a read), sampled at 13 us, released at 60 us. Pushes one
;                      word with the bits seen on the line in [31:24]. To read a
;                      byte, touch 0xFF.
.program onewire
.define CLKDIV 50
.clkdiv CLKDIV
.out_pins P4 1
.set_pins P4 1
.in_pins P4
.own P4
.out_shift right
.in_shift right
.init_pins 0 0                   ; value 0; released
.wrap_target
    pull block
    out x, 1
    jmp !x, byte
reset:
    set pindirs, 1               ; pull low
    set y, 14
low:
    jmp y--, low [31]            ; 15 x 32 us
    set pindirs, 0 [31]          ; release
    nop [31]
    nop [5]                      ; 70 us after release
    in pins, 1                   ; presence: 0 = a device pulled the line low
    push
    set y, 12
recover:
    jmp y--, recover [31]
    jmp end
byte:
    set y, 7
slot:
    set pindirs, 1 [4]           ; 5 us low
    out pindirs, 1 [7]           ; stay low for a 0, release for a 1 or a read
    in pins, 1 [31]              ; sample at 13 us
    nop [14]
    set pindirs, 0 [9]           ; release at 60 us, 10 us recovery
    jmp y--, slot
    push
end:
    nop
.wrap
