"""Independent SPI target (peripheral) model, written from the SPI mode definitions.

Mode = (CPOL << 1) | CPHA. CPOL is the SCK idle level.
CPHA=0: the first bit is on MISO when CS_n falls; data is sampled on the
leading SCK edge and changed on the trailing edge.
CPHA=1: data is changed on the leading edge and sampled on the trailing edge.
MSB first, 8-bit words. The model polls the lines every clock and records
every MOSI byte per CS frame, answering with bytes from `reply`.
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge


class SpiDevice:
    def __init__(self, clk, level, drive, sck: int, cs: int, mosi: int, miso: int, mode: int):
        self.clk, self.level, self.drive = clk, level, drive
        self.p_sck, self.p_cs, self.p_mosi, self.p_miso = sck, cs, mosi, miso
        self.cpol, self.cpha = mode >> 1, mode & 1
        self.frames: list[list[int]] = []
        self.reply: list[int] = []
        self.errors: list[str] = []
        self.edges: list[int] = []

    def _next(self) -> int:
        return self.reply.pop(0) if self.reply else 0

    async def run(self):
        prev_cs, prev_sck = 1, self.cpol
        frame: list[int] | None = None
        rx = k = 0
        tx = None
        pending = False
        cyc = 0
        while True:
            await RisingEdge(self.clk)
            cyc += 1
            cs, sck = self.level(self.p_cs), self.level(self.p_sck)
            if prev_cs and not cs:
                # a byte fetched at the end of the last frame but never clocked out is kept
                frame, rx, k = [], 0, 0
                tx = tx if (tx is not None and pending) else self._next()
                pending = False
                if sck != self.cpol:
                    self.errors.append("SCK not at CPOL when CS_n fell")
                if self.cpha == 0:
                    self.drive(self.p_miso, (tx >> 7) & 1)
            elif not cs and sck != prev_sck:
                self.edges.append(cyc)
                leading = prev_sck == self.cpol
                sample = leading if self.cpha == 0 else not leading
                if sample:
                    rx, k = (rx << 1) | self.level(self.p_mosi), k + 1
                    if k == 8:
                        frame.append(rx)
                        rx, k, tx = 0, 0, None   # next byte fetched only if the frame goes on
                else:
                    if tx is None:
                        tx, pending = self._next(), (k == 0)
                    elif k:
                        pending = False
                    self.drive(self.p_miso, (tx >> (7 - k)) & 1)
            elif not prev_cs and cs:
                if frame is not None:
                    if k:
                        self.errors.append(f"frame ended {k} bits into a byte")
                    if sck != self.cpol:
                        self.errors.append("SCK not at CPOL when CS_n rose")
                    self.frames.append(frame)
                frame = None
            prev_cs, prev_sck = cs, sck
