"""Protocol Emulator ISA: encoding tables and register map shared by the assembler,
the reference model, the loaders and the tests. docs/reference.md is the human version."""

# ---------------------------------------------------------------- instruction
# [15:13] opcode  [12:8] side-set + delay  [7:0] operands
OP = {"jmp": 0, "wait": 1, "in": 2, "out": 3, "pushpull": 4, "mov": 5, "evt": 6, "set": 7}

JMP_COND = {"": 0, "always": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "pin": 5, "!osre": 6, "timeout": 7}
WAIT_SRC = {"gpio": 0, "pin": 1, "evt": 2, "lut": 3}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "lut": 4, "evts": 5, "isr": 6, "osr": 7}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 3, "timeout": 4, "pc": 5, "isr": 6, "osr": 7}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "lut": 4, "status": 5, "isr": 6, "osr": 7}
MOV_OP = {"none": 0, "invert": 1, "reverse": 2, "inc": 3}
EVT_OP = {"set": 0, "clr": 1, "setwait": 2, "waitclr": 3}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}

NUM_PINS = 20
IMEM_DEPTH = 32
FIFO_DEPTH = 4
NUM_LUTS = 8

# ----------------------------------------------------------------- registers
# Address = page << 8 | offset.  Page 0 = global, page 1 + e = engine e.
G_ID, G_SCRATCH, G_CAPS, G_CTRL, G_ACTIVE, G_EVENTS, G_PINS_IN, G_PIN_OUT, G_PIN_OE = range(9)
CHIP_ID = 0x5045_0001

E_IMEM = 0x00          # 0x00..0x1F
E_CLKDIV = 0x20
E_EXECCTRL = 0x21      # [4:0] wrap_bottom [12:8] wrap_top [20:16] start_pc [28:24] jmp_src [31] sleep_en
E_SHIFTCTRL = 0x22     # [0] in_right [1] out_right [2] autopush [3] autopull [8:4] push_th [13:9] pull_th
                       # [15:14] side_count [16] side_pindir
E_PINCTRL = 0x23       # [4:0] out_base [10:5] out_count [15:11] set_base [18:16] set_count
                       # [23:19] side_base [28:24] in_base
E_PINMASK = 0x24
E_TIMEOUT = 0x25
E_X, E_Y, E_ISR, E_OSR, E_STATUS = 0x26, 0x27, 0x28, 0x29, 0x2A
E_TXFIFO, E_RXFIFO = 0x2B, 0x2C
E_POUT, E_POE, E_DEBUG = 0x2D, 0x2E, 0x2F
E_LUT = 0x30           # 0x30+k = {sel[15:0], tt[15:0]}
E_LUTCTRL = 0x38       # 0x38+k = {pin[4:0], pin_en, tick_clk, registered}

# LUT input sources (4-bit select)
LUT_SRC = {**{f"in{i}": i for i in range(6)}, "out0": 6, "side0": 7, **{f"l{i}": 8 + i for i in range(8)}}


def engine_addr(engine: int, offset: int) -> int:
    return ((engine + 1) << 8) | offset


def pack_execctrl(wrap_bottom=0, wrap_top=31, start_pc=0, jmp_src=0, sleep_en=0):
    return wrap_bottom | wrap_top << 8 | start_pc << 16 | jmp_src << 24 | sleep_en << 31


def pack_shiftctrl(in_right=0, out_right=0, autopush=0, autopull=0, push_th=0, pull_th=0,
                   side_count=0, side_pindir=0):
    return (in_right | out_right << 1 | autopush << 2 | autopull << 3 | (push_th & 31) << 4
            | (pull_th & 31) << 9 | side_count << 14 | side_pindir << 16)


def pack_pinctrl(out_base=0, out_count=0, set_base=0, set_count=0, side_base=0, in_base=0):
    return out_base | out_count << 5 | set_base << 11 | set_count << 16 | side_base << 19 | in_base << 24


def pack_lutctrl(registered=0, tick_clk=0, pin_en=0, pin=0):
    return registered | tick_clk << 1 | pin_en << 2 | pin << 3
