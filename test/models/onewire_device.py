"""Independent 1-Wire device model (DS18B20-like), written from the Maxim/Analog
Devices 1-Wire timing (application note 126, standard speed).

The device watches the open-drain line every clock and times the low pulses:
  * low for >= 480 us: a reset; 30 us after the line is released the device pulls
    it low for 120 us (presence pulse)
  * master write slot: a low pulse shorter than 15 us is a 1, 60-120 us is a 0
    (the device samples 30 us after the falling edge, like the real part)
  * master read slot: when the device has a 0 to send, it holds the line low for
    30 us from the master's falling edge; a 1 leaves it released
Commands: READ ROM (0x33), SKIP ROM (0xCC), READ SCRATCHPAD (0xBE) after a ROM
command. Bytes go LSB first. ROM and scratchpad carry the Dallas CRC-8.
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge


def crc8(data: bytes) -> int:
    """Dallas/Maxim CRC-8 (x^8 + x^5 + x^4 + 1, reflected)."""
    crc = 0
    for byte in data:
        for _ in range(8):
            mix = (crc ^ byte) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            byte >>= 1
    return crc


class OneWireDevice:
    def __init__(self, clk, level, drive, pin: int, clk_per_us: float, serial: bytes, temp_raw: int):
        self.clk, self.level, self.drive = clk, level, drive
        self.pin = pin
        self.us = clk_per_us
        rom = bytes([0x28]) + serial
        self.rom = rom + bytes([crc8(rom)])
        sp = bytes([temp_raw & 0xFF, (temp_raw >> 8) & 0xFF, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10])
        self.scratchpad = sp + bytes([crc8(sp)])
        self.state = "IDLE"
        self.rx_bits: list[int] = []
        self.tx_bits: list[int] = []
        self.commands: list[int] = []
        self.resets = 0
        self.errors: list[str] = []
        self.low_pulses: list[float] = []   # master low pulse widths in us (write/read slots)

    def _send(self, data: bytes) -> None:
        self.tx_bits = [(b >> i) & 1 for b in data for i in range(8)]
        self.state = "TX"

    def _byte(self, v: int) -> None:
        self.commands.append(v)
        if self.state == "ROM":
            if v == 0x33:
                self._send(self.rom)
            elif v == 0xCC:
                self.state = "FUNC"
            else:
                self.errors.append(f"unknown ROM command {v:#04x}")
                self.state = "IDLE"
        elif self.state == "FUNC":
            if v == 0xBE:
                self._send(self.scratchpad)
            else:
                self.errors.append(f"unknown function command {v:#04x}")
                self.state = "IDLE"

    async def run(self):
        t = 0
        fall = None           # time the master pulled the line low
        hold_until = None     # we are pulling the line low until this time
        presence_at = None
        dev_held = False      # we stretched this slot's low pulse (sending a 0)
        sample_at = None      # write-slot sample point (30 us after the falling edge)
        prev = 1
        while True:
            await RisingEdge(self.clk)
            t += 1
            # our own drive first, so `level` below is the line as everyone sees it
            if presence_at is not None and t >= presence_at:
                self.drive(self.pin, 0)
                hold_until, presence_at = t + 120 * self.us, None
            if hold_until is not None and t >= hold_until:
                self.drive(self.pin, None)
                hold_until = None
            line = self.level(self.pin)
            if prev and not line and hold_until is None:          # master's falling edge
                fall = t
                sample_at = t + round(30 * self.us)
                if self.state == "TX":
                    bit = self.tx_bits.pop(0)
                    if not self.tx_bits:
                        self.state = "IDLE"
                    if bit == 0:
                        self.drive(self.pin, 0)
                        hold_until = t + 30 * self.us
                        dev_held = True
            if t == sample_at and self.state in ("ROM", "FUNC"):
                self.rx_bits.append(line)                         # write slot sample point
                if len(self.rx_bits) == 8:
                    v = sum(b << i for i, b in enumerate(self.rx_bits))
                    self.rx_bits = []
                    self._byte(v)
            if not prev and line and fall is not None:            # line released
                width = (t - fall) / self.us
                if width >= 480:
                    self.resets += 1
                    self.state, self.rx_bits = "ROM", []
                    presence_at = t + 30 * self.us
                elif not dev_held:
                    self.low_pulses.append(width)
                fall, dev_held = None, False
            prev = line
