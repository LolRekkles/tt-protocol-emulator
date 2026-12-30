; Low-speed USB (1.5 Mbit/s) host: whole transactions, including the ACK.
;   D+ = P6 (uio[6]), D- = P7 (uio[7]); 15 kohm pull-downs on both, as on any
;   host port. The device pulls D- up to 3.3 V. Needs a 30 MHz clock.
; 10 ticks per bit: f_clk = 15 MHz * CLKDIV.
;
; The host processor codes packets with drivers.py (CRC, bit stuffing, NRZI) into
; the level of D+ per bit time; LUT 3 makes D- its complement, and the side-set
; bit pulls both low for the EOP. A packet is 7 bits (bit times - 1), 1 bit (wait
; for a reply), then the levels.
;
; Replies are what cannot be left to the host processor: a device's data must be
; ACKed within 7.5 bit times, less than one read on the host link takes. So the
; engine does it: a packet that waits for a reply is followed by one more word,
; the ACK packet, which is sent if the reply is long enough to carry data
; (24 bit times or more) and dropped otherwise (NAK, ACK, STALL or silence).
;
; Receiving, the engine re-centres on every edge (LUT 2), so the device's clock
; may be 1.5 % off. It pushes the level of D+ per bit time, MSB first, then a 0, a
; 1 to mark the end, and zeros to fill the word; a single 0 word means no reply.
; The CRC is checked by the host processor after the ACK has gone out, so a
; packet damaged on the wire is detected but not sent again by the device.
;
; An IN transaction is 3 words and fits the FIFO. For SETUP and OUT (up to 7
; words) keep writing without a pause: one word lasts 21 us on the wire.
.program usb_ls_host
.define CLKDIV 2
.clkdiv CLKDIV
.in_pins P6                      ; in0 = D+, in1 = D-
.out_pins P6 1
.set_pins P6 2
.side_set 1
.side_pins P14                   ; not owned: only LUT 3 sees it
.jmp_pin l0
.lut 0 = ~in0 & ~in1             ; both low: end of packet
.lut 1 = in0 registered tick
.lut 2 = in0 ^ l1                ; an edge
.lut 3 = ~(out0 | side0) pin P7
.own P6-P7
.out_shift left autopull 32
.in_shift left autopush 32
.timeout 6                       ; no edge near the end of this bit
.init_pins 0 0                   ; released
.wrap_target
top:
    pull block           side 0  ; next packet (drops what is left of the last word)
    out x, 7             side 0
    out y, 1             side 0  ; 1 = wait for a reply
    set pindirs, 3       side 0  ; drive J
txbit:
    out pins, 1          side 0 [8]
    jmp x--, txbit       side 0
    set pins, 0          side 1 [15]  ; EOP: both low for 2 bit times
    nop                  side 1 [3]
    nop                  side 0 [8]   ; J for 1 bit time
    set pindirs, 0       side 0
    jmp !y, top          side 0
    set x, 31            side 0  ; reply: up to 25 bit times to start
waitk:
    wait 1 gpio 6        side 0
    jmp timeout, none    side 0
    set x, 23            side 0
edge:
    nop                  side 0 [1]
sample:
    in pins, 1           side 0  ; the middle of a bit
    jmp pin, eop         side 0
    jmp x--, next        side 0
    set y, 0             side 0  ; 24 bit times: this is data
next:
    wait 1 lut 2         side 0
    jmp timeout, sample  side 0
    jmp edge             side 0
none:
    jmp x--, waitk       side 0
eop:                             ; (no reply: 32 zeros)
    in lut, 1            side 0  ; LUT 0: the end mark
    set x, 30            side 0
fill:                            ; zeros up to a word; also waits out the EOP
    in null, 1           side 0
    jmp x--, fill        side 0
    mov isr, null        side 0
    jmp !y, top          side 0  ; data: go on with the ACK
    pull block           side 0  ; else drop it
.wrap
