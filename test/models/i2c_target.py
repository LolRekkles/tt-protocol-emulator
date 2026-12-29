"""Independent I2C target model (EEPROM-like), written from the I2C-bus specification (UM10204).

- START = SDA falls while SCL is high; STOP = SDA rises while SCL is high.
- Address byte: 7-bit address + R/W bit. ACKs its own address, ignores others.
- Write: the first data byte sets the register pointer, later bytes are stored
  at the pointer (auto-increment). Every byte is ACKed.
- Read: sends mem[pointer++] MSB first; stops after the controller NACKs.
- Drives SDA only low (open drain), and only changes it while SCL is low.
- Optional clock stretching: after the ACK clock of every byte, holds SCL low
  for `stretch_clks` clocks.
- Checks SCL low/high minimum times (in clocks) between START and STOP.

Polls the bus every clock (the bus is far slower than the clock).
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge


class I2cTarget:
    def __init__(self, clk, level, drive, sda: int, scl: int, addr: int = 0x50,
                 stretch_clks: int = 0, t_low_min: int = 0, t_high_min: int = 0):
        self.clk, self.level, self.drive = clk, level, drive
        self.p_sda, self.p_scl, self.addr = sda, scl, addr
        self.stretch_clks = stretch_clks
        self.t_low_min, self.t_high_min = t_low_min, t_high_min
        self.mem = [0] * 256
        self.ptr = 0
        self.log: list[str] = []
        self.errors: list[str] = []
        self.scl_rises: list[int] = []

    def _sda_low(self, low: bool):
        self.drive(self.p_sda, 0 if low else None)

    async def run(self):
        mode = "idle"        # idle | rx | tx
        kind = "addr"        # rx: addr | ptr | data
        n = 0                # bits sampled in this byte
        ack = False          # in the 9th (ACK) clock
        sh = 0
        out = 0
        next_mode = "idle"
        stretch_left = 0
        prev_sda, prev_scl = 1, 1
        t_edge, cyc = 0, 0
        while True:
            await RisingEdge(self.clk)
            cyc += 1
            t_edge += 1
            if stretch_left:
                stretch_left -= 1
                if stretch_left == 0:
                    self.drive(self.p_scl, None)
            sda, scl = self.level(self.p_sda), self.level(self.p_scl)

            if scl and prev_scl and sda != prev_sda:          # START / STOP
                if sda == 0:
                    self.log.append("S")
                    mode, kind, n, ack, sh = "rx", "addr", 0, False, 0
                else:
                    self.log.append("P")
                    mode = "idle"
                self._sda_low(False)
            elif scl and not prev_scl:                         # SCL rises: sample
                if mode != "idle" and self.t_low_min and t_edge < self.t_low_min:
                    self.errors.append(f"SCL low for {t_edge} < {self.t_low_min} clocks")
                self.scl_rises.append(cyc)
                t_edge = 0
                if mode == "rx" and not ack:
                    sh, n = (sh << 1) | sda, n + 1
                elif mode == "tx" and not ack:
                    n += 1
                elif mode == "tx" and ack:
                    self.log.append("NACK" if sda else "ACK")
                    next_mode = "idle" if sda else "tx"
            elif prev_scl and not scl:                         # SCL falls: drive
                if mode != "idle" and self.t_high_min and t_edge < self.t_high_min:
                    self.errors.append(f"SCL high for {t_edge} < {self.t_high_min} clocks")
                t_edge = 0
                if mode == "rx" and not ack and n == 8:
                    byte = sh & 0xFF
                    if kind == "addr":
                        if byte >> 1 != self.addr:
                            self.log.append(f"a{byte:02x}")
                            mode = "idle"
                            continue
                        self.log.append(f"A{byte:02x}")
                        next_mode = "tx" if byte & 1 else "rx"
                        kind = "ptr"
                    else:
                        self.log.append(f"W{byte:02x}")
                        if kind == "ptr":
                            self.ptr, kind = byte, "data"
                        else:
                            self.mem[self.ptr & 0xFF] = byte
                            self.ptr += 1
                        next_mode = "rx"
                    ack = True
                    self._sda_low(True)                         # ACK
                elif mode == "tx" and not ack:
                    if n == 8:
                        ack = True
                        self._sda_low(False)                    # controller ACKs
                    else:
                        self._sda_low(not (out >> (7 - n)) & 1)
                elif ack:                                       # end of the ACK clock
                    ack = False
                    mode, n, sh = next_mode, 0, 0
                    if mode == "tx":
                        out = self.mem[self.ptr & 0xFF]
                        self.ptr += 1
                        self.log.append(f"R{out:02x}")
                        self._sda_low(not (out >> 7) & 1)
                    else:
                        self._sda_low(False)
                    if self.stretch_clks and mode != "idle":
                        self.drive(self.p_scl, 0)
                        stretch_left = self.stretch_clks
            prev_sda, prev_scl = sda, scl
