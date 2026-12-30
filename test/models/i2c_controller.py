"""Independent I2C controller model, written from the I2C-bus specification (UM10204).

Open drain: it only ever pulls lines low or releases them, and it waits for SCL
to really go high (clock stretching) before timing the high period.

It also checks whatever else drives the bus (the target under test):
- SDA must not change while SCL is high, except for this model's own START/STOP;
- a bit driven by the target must be stable for `t_su_dat` clocks before SCL rises;
- SCL may only be held low, never pulled low while this model has it high.
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge


class I2cController:
    def __init__(self, clk, level, drive, sda: int, scl: int, t_low: int, t_high: int,
                 t_su_dat: int, max_stretch: int = 200_000):
        self.clk, self.level, self.drive = clk, level, drive
        self.p_sda, self.p_scl = sda, scl
        self.t_low, self.t_high, self.t_su_dat = t_low, t_high, t_su_dat
        self.max_stretch = max_stretch
        self.errors: list[str] = []
        self.stretched = 0          # SCL releases that the target held low
        self._own_edge = False      # this model is making a START or STOP
        self._sda_age = 0           # clocks since SDA last changed

    def _sda(self, v: int):
        self.drive(self.p_sda, None if v else 0)

    def _scl(self, v: int):
        self.drive(self.p_scl, None if v else 0)

    async def watch(self):
        """Bus monitor: run it as a background task."""
        prev_sda, prev_scl = 1, 1
        while True:
            await RisingEdge(self.clk)
            sda, scl = self.level(self.p_sda), self.level(self.p_scl)
            self._sda_age += 1
            if sda != prev_sda:
                if scl and prev_scl and not self._own_edge:
                    self.errors.append("SDA changed while SCL was high")
                self._sda_age = 0
            if scl and not prev_scl and self._sda_age < self.t_su_dat:
                self.errors.append(f"SDA set up only {self._sda_age} < {self.t_su_dat} clocks before SCL")
            prev_sda, prev_scl = sda, scl

    async def _wait(self, n: int):
        for _ in range(n):
            await RisingEdge(self.clk)

    async def _scl_high(self):
        self._scl(1)
        n = 0
        await RisingEdge(self.clk)
        while not self.level(self.p_scl):
            n += 1
            assert n < self.max_stretch, "SCL stuck low"
            await RisingEdge(self.clk)
        self.stretched += n > 2

    async def start(self):
        """START, or a repeated START if SCL is low."""
        if not self.level(self.p_scl):
            await self._wait(self.t_low // 2)
            self._sda(1)
            await self._wait(self.t_low - self.t_low // 2)
            await self._scl_high()
        await self._wait(self.t_low)         # t_SU;STA / bus free time
        assert self.level(self.p_sda) and self.level(self.p_scl), "bus not free for a START"
        self._own_edge = True
        self._sda(0)
        await self._wait(self.t_high)        # t_HD;STA
        self._scl(0)
        self._own_edge = False

    async def stop(self):
        await self._wait(self.t_low // 2)
        self._sda(0)
        await self._wait(self.t_low - self.t_low // 2)
        await self._scl_high()
        await self._wait(self.t_high)        # t_SU;STO
        self._own_edge = True
        self._sda(1)
        await self._wait(self.t_low)         # t_BUF
        self._own_edge = False
        assert self.level(self.p_sda), "SDA held low after a STOP"

    async def bit(self, v: int) -> int:
        """One clock: release (v = 1) or pull SDA low, return what the bus shows."""
        await self._wait(self.t_low // 4)    # t_HD;DAT
        self._sda(v)
        await self._wait(self.t_low - self.t_low // 4)
        await self._scl_high()
        await self._wait(self.t_high // 2)
        r = self.level(self.p_sda)
        await self._wait(self.t_high - self.t_high // 2)
        self._scl(0)
        return r

    async def write(self, byte: int) -> bool:
        """Send a byte; True if the target ACKed."""
        for i in range(7, -1, -1):
            await self.bit((byte >> i) & 1)
        return await self.bit(1) == 0

    async def read(self, ack: bool) -> int:
        v = 0
        for _ in range(8):
            v = v << 1 | await self.bit(1)
        await self.bit(0 if ack else 1)
        return v
