; Quadrature encoder decoder using the LUT helper.   A = P17 (ui[5]), B = P18 (ui[6])
; The LUTs detect an edge on A or B and its direction in the same clock; the
; engine counts in X (read it at any time through the X register).
; X counts up when A changes to differ from the previous B (A leads B).
; With .sleep the engine sleeps between edges.
.program quadrature
.clkdiv 1
.in_pins P17
.jmp_pin L3
.sleep
.lut 0 = in0 registered                  ; A, previous clock
.lut 1 = in1 registered                  ; B, previous clock
.lut 2 = (in0 ^ l0) | (in1 ^ l1)         ; an edge on A or B (this clock)
.lut 3 = in0 ^ l1 registered             ; direction, valid the clock after the edge
.wrap_target
top:
    wait 1 lut 2
    jmp pin, up
    jmp x--, top                 ; down (the jump is taken or not, X decrements)
    jmp top
up:
    mov x, x+1
.wrap
