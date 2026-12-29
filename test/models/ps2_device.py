"""Independent PS/2 device model (keyboard to host), from the PS/2 protocol timing.

The device generates CLK (10-16.7 kHz; here 12.5 kHz: 40 us low, 40 us high) and
changes DATA while CLK is high; the host reads DATA on the falling edge. Both
lines are open collector: the model pulls them low or releases them (the bench
pulls them up). Frame: start 0, 8 data bits LSB first, odd parity, stop 1.
"""
from __future__ import annotations

from cocotb.triggers import ClockCycles


class Ps2Device:
    def __init__(self, clk, drive, clk_pin: int, data_pin: int, clk_per_us: float):
        self.clk, self.drive = clk, drive
        self.p_clk, self.p_data = clk_pin, data_pin
        self.us = clk_per_us

    def _oc(self, pin: int, v: int) -> None:
        self.drive(pin, 0 if v == 0 else None)

    async def send(self, byte: int, bad_parity: bool = False, stop_after: int | None = None) -> None:
        par = 1 ^ (bin(byte & 0xFF).count("1") & 1)        # odd parity
        bits = [0] + [(byte >> i) & 1 for i in range(8)] + [par ^ int(bad_parity), 1]
        for b in bits[:stop_after]:
            self._oc(self.p_data, b)
            await ClockCycles(self.clk, round(20 * self.us))       # DATA settles while CLK is high
            self._oc(self.p_clk, 0)
            await ClockCycles(self.clk, round(40 * self.us))
            self._oc(self.p_clk, 1)
            await ClockCycles(self.clk, round(20 * self.us))
        self._oc(self.p_data, 1)
        await ClockCycles(self.clk, round(300 * self.us))          # gap between frames
