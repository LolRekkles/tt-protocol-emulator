"""Independent JTAG TAP model (IEEE 1149.1), written from the standard's state diagram.

One device with a 4-bit instruction register. After Test-Logic-Reset the
instruction is IDCODE (32-bit data register); BYPASS (all ones) selects the
1-bit bypass register. TMS and TDI are sampled on the rising edge of TCK and TDO
changes on the falling edge, driven only in Shift-IR / Shift-DR (released
otherwise). Capture-IR loads 0b0001, as the standard requires (LSBs = 01).
The model polls the lines every clock, like the other bus models.
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge

# next state for TMS = 0 / TMS = 1
NEXT = {
    "TLR": ("RTI", "TLR"),
    "RTI": ("RTI", "SELDR"),
    "SELDR": ("CAPDR", "SELIR"),
    "CAPDR": ("SHDR", "EX1DR"),
    "SHDR": ("SHDR", "EX1DR"),
    "EX1DR": ("PADR", "UPDR"),
    "PADR": ("PADR", "EX2DR"),
    "EX2DR": ("SHDR", "UPDR"),
    "UPDR": ("RTI", "SELDR"),
    "SELIR": ("CAPIR", "TLR"),
    "CAPIR": ("SHIR", "EX1IR"),
    "SHIR": ("SHIR", "EX1IR"),
    "EX1IR": ("PAIR", "UPIR"),
    "PAIR": ("PAIR", "EX2IR"),
    "EX2IR": ("SHIR", "UPIR"),
    "UPIR": ("RTI", "SELDR"),
}

IR_LEN = 4
IR_IDCODE = 0b0001
IR_BYPASS = 0b1111


class JtagTap:
    def __init__(self, clk, level, drive, tck: int, tms: int, tdi: int, tdo: int, idcode: int):
        assert idcode & 1, "IDCODE bit 0 is always 1"
        self.clk, self.level, self.drive = clk, level, drive
        self.p_tck, self.p_tms, self.p_tdi, self.p_tdo = tck, tms, tdi, tdo
        self.idcode = idcode
        self.state = "TLR"
        self.ir = IR_IDCODE
        self.sr = 0          # the selected shift register
        self.sr_len = 0
        self.states: list[str] = []   # state at every rising edge (for debugging)

    def _capture_dr(self):
        if self.ir == IR_IDCODE:
            self.sr, self.sr_len = self.idcode, 32
        else:                 # BYPASS and every unknown instruction
            self.sr, self.sr_len = 0, 1

    def _rising(self, tms: int, tdi: int):
        s = self.state
        self.states.append(s)
        if s == "CAPDR":
            self._capture_dr()
        elif s == "CAPIR":
            self.sr, self.sr_len = 0b0001, IR_LEN
        elif s in ("SHDR", "SHIR"):
            self.sr = (self.sr >> 1) | (tdi << (self.sr_len - 1))
        self.state = NEXT[s][tms]
        if self.state == "TLR":
            self.ir = IR_IDCODE

    def _falling(self):
        if self.state == "UPIR":
            self.ir = self.sr & ((1 << IR_LEN) - 1)
        if self.state in ("SHDR", "SHIR"):
            self.drive(self.p_tdo, self.sr & 1)
        else:
            self.drive(self.p_tdo, None)

    async def run(self):
        prev = self.level(self.p_tck)
        self.drive(self.p_tdo, None)
        while True:
            await RisingEdge(self.clk)
            tck = self.level(self.p_tck)
            if tck and not prev:
                self._rising(self.level(self.p_tms), self.level(self.p_tdi))
            elif prev and not tck:
                self._falling()
            prev = tck
