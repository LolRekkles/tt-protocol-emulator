; I2C controller (open drain). At 50 MHz: 100 kHz = CLKDIV 25, D 9 (20 ticks/bit);
; 400 kHz = CLKDIV 6, D 10 (21 ticks/bit = 397 kHz).
;   SDA = P0 (uio[0]), SCL = P1 (uio[1]); external pull-ups required.
; Pins are only ever driven low (pin direction = output with value 0) or released.
; Clock stretching: every SCL release waits for SCL to really go high, with a
; timeout (the sticky timeout bit in STATUS reports a stuck bus).
;
; Host pushes one command word per bus action:
;   0x8000_0000  START (a repeated START if the bus is already ours)
;   0xC000_0000  STOP
;   0b0 dddddddd a << 22   send 9 bits, *inverted* (1 = pull low): 8 data bits MSB first,
;                          then the ACK bit (0 = release for the target's ACK;
;                          when reading, data = 0 and a = 1 to ACK, 0 to NACK)
; Every byte pushes the 9 bits seen on SDA (bits [8:1] data, bit 0 = ACK, 0 = acked).
.program i2c_ctrl
.define CLKDIV 25
.define D 9
.clkdiv CLKDIV
.side_set 1 pindirs              ; side 1 = SCL pulled low, side 0 = released
.side_pins P1
.out_pins P0 1                   ; SDA via pin direction
.set_pins P0 1
.in_pins P0
.own P0-P1
.out_shift left
.in_shift left autopush 9
.timeout 2000                    ; ticks a target may stretch SCL
.init_pins 0 0                   ; values 0; directions 0 = released
idle:
    pull block           side 0
    out x, 1             side 0
    jmp !x, data         side 0
    out x, 1             side 0
    jmp !x, start_tail   side 0  ; START from idle
    jmp idle             side 0  ; STOP while idle: nothing to do
held:
    pull block           side 1
    out x, 1             side 1
    jmp !x, data         side 1
    out x, 1             side 1
    jmp !x, rstart       side 1
stop:
    set pindirs, 1       side 1 [D]   ; SDA low
    nop                  side 0 [D]   ; release SCL
    wait 1 gpio 1        side 0       ; clock stretching
    set pindirs, 0       side 0 [D]   ; SDA rises while SCL high: STOP
    jmp idle             side 0
rstart:
    set pindirs, 0       side 1 [D]   ; release SDA
    nop                  side 0 [D]   ; release SCL
    wait 1 gpio 1        side 0
start_tail:
    set pindirs, 1       side 0 [D]   ; SDA falls while SCL high: START
    jmp held             side 1 [D]   ; SCL low
data:
    set y, 8             side 1
bit:
    out pindirs, 1       side 1 [D]   ; SCL low, then SDA (hold time = 1 tick)
    nop                  side 0 [1]   ; release SCL
    wait 1 gpio 1        side 0       ; clock stretching
    in pins, 1           side 0 [5]   ; sample SDA while SCL is high
    jmp y--, bit         side 1       ; SCL low
    jmp held             side 1
