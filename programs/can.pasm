; CAN transmitter with bitwise arbitration (classic CAN 2.0A), for a CAN transceiver.
;   TXD = P10 (uo[2]), RXD = P17 (ui[5]); dominant = 0, recessive = 1
; 10 ticks per bit, sampled at 70%: bit rate = f_clk / (10 * CLKDIV)
; (500 kbit/s at 50 MHz with CLKDIV 10, or at 30 MHz with CLKDIV 6; 33.3 MHz has no
; whole divider for the standard CAN rates, so run the chip at 30 MHz for CAN).
; The host builds the frame (stuffing, CRC-15) with drivers.can_frame; the engine
; sends it bit by bit.
; LUT 0 compares the bit being sent with the bus at the sample point. For the
; "checked" bits (SOF to the CRC delimiter) a mismatch stops the frame at once
; and releases the bus: a lost arbitration (we sent recessive, another node
; dominant) or a bit error. The rest of that frame's bits are then read from the
; FIFO and dropped, so the host can simply send the frame again later.
; The "unchecked" bits (ACK slot, ACK delimiter, EOF) are sent recessive and read
; back, so the host sees whether a receiver ACKed.
; No resynchronisation inside a frame: both clocks must be accurate
; (fine for crystal clocks and frames of this length). A frame longer than the
; header plus 3 words (more than about 4 data bytes) needs the host to keep
; pushing while it is sent; at 500 kbit/s one word lasts 64 us.
; TXD reads 0 (dominant) until the program is loaded: load it before enabling
; the transceiver.
; Host protocol (drivers.can_words / can_result): header
; ((checked - 1) << 16 | (unchecked - 1)), then the bits MSB first. The engine
; pushes two words: the read-back unchecked bits, then a status (0xFFFFFFFF =
; all sent, else the number of checked bits left - 1).
.program can
.define CLKDIV 10
.clkdiv CLKDIV
.out_pins P10 1
.set_pins P10 1
.in_pins P17
.jmp_pin l0
.lut 0 = out0 ^ in0              ; the bus is not what we are sending
.own P10
.out_shift left autopull 32
.in_shift left
.init_pins 0x400 0               ; TXD recessive
.wrap_target
top:
    pull block
    out x, 16                    ; checked bits - 1
    out y, 16                    ; unchecked bits - 1
checked:
    out pins, 1 [6]
    jmp pin, lost                ; sample point
    nop
    jmp x--, checked
unchecked:
    out pins, 1 [6]
    in pins, 1 [1]               ; sample point
    jmp y--, unchecked
    push                         ; read-back bits
    in x, 32                     ; x = 0xFFFFFFFF: all sent
    push                         ; status
    jmp top
lost:
    set pins, 1                  ; back off: recessive
    push                         ; (no read-back bits)
    in x, 32                     ; checked bits left after this one
    push                         ; status
drain_checked:                   ; consume the rest of the frame's bits, so the
    jmp !x, drain_unchecked      ; host's next header is read as a header
    jmp x--, drain_next
drain_next:
    out null, 1
    jmp drain_checked
drain_unchecked:
    out null, 1
    jmp y--, drain_unchecked
.wrap
