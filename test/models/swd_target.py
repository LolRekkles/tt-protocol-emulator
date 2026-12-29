"""Independent SWD target model (ARM ADIv5 Serial Wire Debug, DP registers only).

Written from the ADIv5 packet description:
  * line reset: at least 50 SWCLK cycles with SWDIO high, then an idle (low) cycle
  * request (host drives, LSB first): Start=1, APnDP, RnW, A[2], A[3],
    Parity (even, over APnDP..A[3]), Stop=0, Park=1
  * one turnaround cycle, then a 3-bit ACK from the target (OK = 0b001)
  * read:  32 data bits + parity from the target, then a turnaround
  * write: a turnaround, then 32 data bits + parity from the host
Both sides change SWDIO after a rising SWCLK edge and the receiver samples on
the next rising edge. Cycle by cycle (R = rising edge, counted from the request):
R1-R8 request; R9 turnaround; R10-R12 ACK; read: R13-R45 data and parity,
R46 turnaround; write: R13 turnaround, R14-R46 data and parity. A request that is malformed (bad parity, Stop or Park) gets no
answer: the target then waits for a line reset, as the protocol requires.

DP registers: DPIDR (read, A=0x0), CTRL/STAT (A=0x4; the power-up ACK bits 31
and 29 follow the request bits 30 and 28), SELECT (write, A=0x8), RDBUFF
(read, A=0xC). AP accesses read 0 and accept writes.
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge


def parity(v: int) -> int:
    return bin(v).count("1") & 1


class SwdTarget:
    def __init__(self, clk, level, drive, swclk: int, swdio: int, dpidr: int, chip_drives=None):
        self.clk, self.level, self._drive = clk, level, drive
        # chip_drives(): True while the host has SWDIO enabled as an output. The
        # bench's lines are wired-AND, so a host still driving 1 would not show up
        # as a wrong bit; this catches the push-pull contention instead.
        self.chip_drives = chip_drives
        self.driving = False
        self.p_clk, self.p_io = swclk, swdio
        self.dpidr = dpidr
        self.ctrl = 0
        self.select = 0
        self.state = "LOCKOUT"        # nothing works before the first line reset
        self.ones = 0
        self.req: list[int] = []
        self.out: list[int] = []      # bits still to drive, one per rising edge
        self.wbits: list[int] = []
        self.cur = None               # (apndp, rnw, addr) of the transfer in progress
        self.line_resets = 0
        self.log: list[str] = []      # completed transfers, for the test to check
        self.errors: list[str] = []

    # ------------------------------------------------------------- registers
    def _read(self, apndp: int, addr: int) -> int:
        if apndp:
            return 0
        if addr == 0x0:
            return self.dpidr
        if addr == 0x4:
            c = self.ctrl & ~(0xA << 28)
            return c | ((self.ctrl >> 30) & 1) << 31 | ((self.ctrl >> 28) & 1) << 29
        if addr == 0xC:
            return 0
        self.errors.append(f"read of write-only DP register {addr:#x}")
        return 0

    def _write(self, apndp: int, addr: int, v: int) -> None:
        if apndp:
            return
        if addr == 0x4:
            self.ctrl = v
        elif addr == 0x8:
            self.select = v
        else:
            self.errors.append(f"write to read-only DP register {addr:#x}")

    def drive(self, pin: int, v) -> None:
        self.driving = v is not None
        self._drive(pin, v)

    # ------------------------------------------------------------ one edge
    def _rising(self, b: int) -> None:
        if self.driving and self.chip_drives and self.chip_drives():
            self.errors.append("contention: host and target both drive SWDIO")
        driving = bool(self.out)
        if driving:
            v = self.out.pop(0)
            self.drive(self.p_io, v)
            if not self.out and self.state == "READ_DONE":
                self.state = "RELEASE"
            return
        if self.state == "RELEASE":     # host samples our parity bit; let go of the line
            self.drive(self.p_io, None)
            self.state = "TRN_END"
            return
        if self.state == "TRN_END":     # turnaround cycle: nobody drives
            self.state = "IDLE"
            return
        self.drive(self.p_io, None)

        # host-driven cycles
        self.ones = self.ones + 1 if b else 0
        if self.ones >= 50:
            if self.state not in ("RESET",):
                self.line_resets += 1
            self.state, self.req = "RESET", []
            return
        s = self.state
        if s == "RESET":
            if not b:
                self.state = "IDLE"
        elif s == "IDLE":
            if b:
                self.req, self.state = [1], "REQ"
        elif s == "REQ":
            self.req.append(b)
            if len(self.req) == 8:
                self._request()
        elif s == "TRN_ACK":            # turnaround cycle: start driving the ACK
            ack = [1, 0, 0]
            apndp, rnw, addr = self.cur
            if rnw:
                v = self._read(apndp, addr)
                data = [(v >> i) & 1 for i in range(32)] + [parity(v)]
                self.out = ack[1:] + data
                self.drive(self.p_io, ack[0])
                self.state = "READ_DONE"
                self.log.append(f"R {'AP' if apndp else 'DP'} {addr:#x} = {v:#010x}")
            else:
                self.out = ack[1:]
                self.drive(self.p_io, ack[0])
                self.state = "WRITE_TRN"
        elif s == "WRITE_TRN":          # host samples our last ACK bit; we let go
            self.state = "WRITE_TRN2"
        elif s == "WRITE_TRN2":         # turnaround cycle before the host's write data
            self.wbits, self.state = [], "WDATA"
        elif s == "WDATA":
            self.wbits.append(b)
            if len(self.wbits) == 33:
                v = sum(x << i for i, x in enumerate(self.wbits[:32]))
                apndp, rnw, addr = self.cur
                if parity(v) != self.wbits[32]:
                    self.errors.append(f"write data parity error ({v:#010x})")
                else:
                    self._write(apndp, addr, v)
                    self.log.append(f"W {'AP' if apndp else 'DP'} {addr:#x} = {v:#010x}")
                self.state = "IDLE"
        # LOCKOUT / ERROR: ignore everything until a line reset

    def _request(self) -> None:
        start, apndp, rnw, a2, a3, par, stop, park = self.req
        if not (start == 1 and stop == 0 and park == 1 and par == parity(apndp | rnw << 1 | a2 << 2 | a3 << 3)):
            self.errors.append(f"bad request {self.req}")
            self.state = "ERROR"
            return
        self.cur = (apndp, rnw, a2 << 2 | a3 << 3)
        self.state = "TRN_ACK"

    async def run(self):
        prev = self.level(self.p_clk)
        self.drive(self.p_io, None)
        while True:
            await RisingEdge(self.clk)
            c = self.level(self.p_clk)
            if c and not prev:
                self._rising(self.level(self.p_io))
            prev = c
