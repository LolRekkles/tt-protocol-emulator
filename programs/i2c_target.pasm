; I2C target (peripheral), 7-bit address, 100/400 kHz, with clock stretching.
;   SDA = P2 (uio[2]), SCL = P3 (uio[3]); external pull-ups required.
; Pins are only ever driven low (pin direction = output with value 0) or released.
;
; The engine matches the address and ACKs it by itself, so other targets' traffic
; never disturbs the host. After that the host decides each byte: the engine
; pushes one word per event and takes one word in reply, holding SCL low until
; it has both been able to push and been given the reply.
;   event 0x200 | address << 1 | R/W   the controller has addressed us
;   event  value << 1 | A              the 9 bits seen on SDA (A = 0: ACKed)
;   reply  bits << 23                  the next 9 bits to put on SDA, *inverted*
;                                      (1 = pull low): i2ct_send / i2ct_receive
; A STOP or repeated START ends the byte in progress without an event.
; The address is in Y (drivers.i2ct_address), written once the engine has started and
; gone to sleep (a few clocks: any write over the host link comes later than that).
;
; The LUTs watch the bus, so START and STOP are seen at any point in a byte:
;   l0, l1  SDA one and two clocks ago
;   l2      SDA has changed during this SCL high period (START or STOP)
;   l3      as l2, but only for a START
;   l4      SDA as it was while SCL was last high
;   l5      SCL high and no START/STOP yet: a bit ends when this goes low
;   l6      give up: START/STOP seen, or (side = 1) the address bit did not match
; The expected address bit is held in SDA's output value while its direction is
; still "released", so comparing it needs no extra pin. The side-set bit is only
; read by l6; its pin (P13) is not owned, so it stays free for other engines.
.program i2c_target
.clkdiv 1
.in_pins P2                      ; in0 = SDA, in1 = SCL
.out_pins P2 1                   ; SDA
.set_pins P3 1                   ; SCL
.side_set 1
.side_pins P13
.jmp_pin l6
.lut 0 = in0 registered
.lut 1 = l0 registered
.lut 2 = in1 & ((l0 ^ l1) | l2) registered
.lut 3 = in1 & ((~l0 & l1) | l3) registered
.lut 4 = (in1 & l0) | (~in1 & l4) registered
.lut 5 = in1 & ~l2
.lut 6 = l2 | (side0 & (l4 ^ out0))
.own P2-P3
.out_shift left
.in_shift left
.init_pins 0 0                   ; values 0; directions 0 = released
.sleep                           ; sleeps between transfers
idle:
    mov pindirs, null    side 1  ; release SDA
    wait 1 lut 3         side 1  ; START
    mov osr, y           side 1
    mov isr, y           side 1  ; its low bits mark the address event
    set x, 6             side 1
    out pins, 1          side 1  ; first expected address bit
    wait 0 gpio 3        side 1
addr:
    wait 1 gpio 3        side 1
    in pins, 1           side 1
    wait 0 lut 5         side 1
    jmp pin, idle        side 1  ; not our address, or START/STOP
    out pins, 1          side 1  ; next expected bit (0 after the last)
    jmp x--, addr        side 1
    wait 1 gpio 3        side 0
    in pins, 1           side 0  ; R/W
    wait 0 gpio 3        side 0
    mov pindirs, ~null   side 0  ; ACK
    wait 1 gpio 3        side 0
    wait 0 gpio 3        side 0
.wrap_target
    set pindirs, 1       side 0  ; hold SCL low
    push block           side 0
    pull block           side 0
    set x, 8             side 0
    out pindirs, 1       side 0 [15]  ; first bit, set up before SCL is released
    set pindirs, 0       side 0
bit:
    wait 1 gpio 3        side 0
    in pins, 1           side 0
    wait 0 lut 5         side 0
    jmp pin, idle        side 0  ; START/STOP
    out pindirs, 1       side 0  ; next bit (released after the 9th)
    jmp x--, bit         side 0
.wrap
