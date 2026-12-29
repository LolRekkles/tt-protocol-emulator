; PS/2 receiver (keyboard or mouse to host). The device drives both lines
; (open collector, pull-ups on the board) and the host reads DATA on every
; falling edge of CLK: start (0), 8 data bits LSB first, odd parity, stop (1).
;   CLK = P5 (uio[5]), DATA = P6 (uio[6]); this program never drives them.
; Tick = CLKDIV clocks (5 us: 250 at 50 MHz, 167 at 33.3 MHz). DATA is sampled one tick after the
; falling edge, well inside the device's 30-50 us clock-low time.
; Between frames the engine sleeps (its clock is off) until CLK falls. Inside a
; frame every WAIT has a 30-tick (150 us) timeout: a frame that stops halfway is
; dropped, the host gets a 0 word, and the next frame is received normally.
; Host protocol (drivers.ps2_frame): one word per frame, the 11 bits in [31:21]
; (start bit lowest); 0 = a frame that was cut short.
.program ps2_rx
.define CLKDIV 250
.clkdiv CLKDIV
.in_pins P6
.in_shift right
.sleep
.wrap_target
idle:
    mov timeout, null        ; no timeout while idle, so the WAIT can sleep
    wait 0 gpio 5            ; the start bit's falling CLK edge
    set y, 30
    mov timeout, y           ; inside a frame: 150 us without an edge = lost frame
    set x, 9                 ; 10 more bits
    in pins, 1               ; start bit
    wait 1 gpio 5
    jmp timeout, lost
bit:
    wait 0 gpio 5
    jmp timeout, lost
    in pins, 1
    wait 1 gpio 5
    jmp timeout, lost
    jmp x--, bit
    push
    jmp idle
lost:
    mov isr, null
    push                     ; report the cut-short frame as 0
.wrap
