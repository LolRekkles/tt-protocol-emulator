"""Independent low-speed USB keyboard (a device), written from the USB 2.0 specification.

Low speed: 1.5 Mbit/s, idle J is D- high. The device has its own clock, which
may be off by `ppm`, and recovers bit timing from the edges like a real one.

It answers on its address: SETUP, IN and OUT on endpoint 0 (GET_DESCRIPTOR,
SET_ADDRESS, SET_CONFIGURATION) and IN on endpoint 1 (8-byte key reports, NAK
when there is none). It keeps its data toggles, retries data that was not
ACKed, and ignores anything with a bad CRC, like the real thing.

Rule breaks by the host go to `errors`: bit timing (7.1.11), EOP width (7.1.13),
bit stuffing (7.1.9), CRC5/CRC16 (8.3.5), gaps between packets (7.1.18).
"""
from __future__ import annotations

from cocotb.triggers import RisingEdge

OUT, IN, SOF, SETUP = 0x1, 0x9, 0x5, 0xD
DATA0, DATA1 = 0x3, 0xB
ACK, NAK, STALL = 0x2, 0xA, 0xE

DEVICE_DESC = bytes([18, 1, 0x10, 0x01, 0, 0, 0, 8, 0x34, 0x12, 0x78, 0x56, 0x00, 0x01, 0, 0, 0, 1])


def _crc_ok(bits: list[int], width: int, poly: int, residual: int) -> bool:
    """Run data + received CRC through the divider; good data leaves the fixed residual."""
    reg = (1 << width) - 1
    for b in bits:
        top = reg >> (width - 1)
        reg = (reg << 1) & ((1 << width) - 1)
        if top ^ b:
            reg ^= poly
    return reg == residual


def _crc16(data: bytes) -> bytes:
    crc = 0xFFFF                                  # reflected form
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    return (crc ^ 0xFFFF).to_bytes(2, "little")


class UsbKeyboard:
    def __init__(self, clk, level, drive, dp: int, dm: int, clk_hz: float = 30e6, ppm: float = 0,
                 reset_us: float = 10.0):
        self.clk, self.level, self.drive, self.dp, self.dm = clk, level, drive, dp, dm
        self.nominal = clk_hz / 1.5e6             # clocks per bit, by the chip's clock
        self.bit = self.nominal * (1 + ppm / 1e6)  # and by the device's own clock
        self.reset_clks = reset_us * clk_hz / 1e6
        self.errors: list[str] = []
        self.log: list[str] = []
        self.reports: list[bytes] = []            # key reports waiting to be fetched
        self.drop_next_ack = False                # pretend the next ACK got lost
        self.corrupt_next = False                 # send the next data packet with a bad CRC
        self.now = 0
        self._bus_reset()

    def _bus_reset(self):
        self.addr, self.new_addr, self.config = 0, None, 0
        self.ep0_out, self.ep0_toggle, self.ep1_toggle = b"", 1, 0
        self.waiting: str | None = None           # which data we sent and want ACKed

    # ------------------------------------------------------------- the wire
    def _line(self) -> str:
        p, m = self.level(self.dp), self.level(self.dm)
        return {(0, 1): "J", (1, 0): "K", (0, 0): "0", (1, 1): "1"}[p, m]

    async def _clk(self):
        await RisingEdge(self.clk)
        self.now += 1

    async def _receive(self) -> list[int] | None:
        """One packet from the first K to the end of its EOP: decoded, unstuffed bits after SYNC."""
        t0, prev, phase, line_bits = self.now, "K", 0.0, []
        while True:
            await self._clk()
            phase += 1
            s = self._line()
            if s != prev and "0" not in (s, prev):
                gap = self.now - t0
                n = round(gap / self.nominal)
                if n < 1 or abs(gap - n * self.nominal) > 0.015 * gap + 1:
                    self.errors.append(f"edge after {gap} clocks is not a whole number of bits")
                t0 = self.now
                phase = 0.0
            if s == "0":
                break
            if phase >= self.bit / 2 and phase - 1 < self.bit / 2:
                line_bits.append(s)
            if phase >= self.bit:
                phase -= self.bit
            prev = s
        se0 = self.now
        while self._line() == "0":
            await self._clk()
            if self.now - se0 == int(self.reset_clks):
                self.log.append("RESET")
                self._bus_reset()
        width = self.now - se0
        if width >= self.reset_clks:
            return None
        if not 1.875 * self.nominal <= width <= 2.25 * self.nominal:
            self.errors.append(f"SE0 of EOP lasts {width} clocks")
        if self._line() != "J":
            self.errors.append("no J after SE0")
        if not line_bits:
            return []                              # a lone EOP: keep-alive
        # NRZI: no change = 1, change = 0
        raw = [int(a == b) for a, b in zip(["J"] + line_bits, line_bits)]
        if raw[:8] != [0] * 7 + [1]:
            self.errors.append(f"bad SYNC {raw[:8]}")
            return None
        out, ones = [], 1
        it = iter(raw[8:])
        for b in it:
            out.append(b)
            ones = ones + 1 if b else 0
            if ones == 6:
                if next(it, 1) != 0:
                    self.errors.append("bit stuffing violated")
                    return None
                ones = 0
        return out

    async def _send(self, payload: bytes):
        """Reply 3 bit times after the EOP: SYNC, payload LSB first, EOP."""
        t = float(self.now)

        async def until(x: float):
            while self.now < x:
                await self._clk()

        t += 3 * self.bit
        await until(t)
        bits = [0] * 7 + [1]
        ones = 1
        for byte in payload:
            for i in range(8):
                b = byte >> i & 1
                bits.append(b)
                ones = ones + 1 if b else 0
                if ones == 6:
                    bits.append(0)
                    ones = 0
        k = 0
        for b in bits:
            k ^= 1 - b
            self.drive(self.dp, k)
            self.drive(self.dm, 1 - k)
            t += self.bit
            await until(t)
        self.drive(self.dp, 0)
        self.drive(self.dm, 0)
        t += 2 * self.bit
        await until(t)
        self.drive(self.dm, 1)
        t += self.bit
        await until(t)
        self.drive(self.dp, None)
        self.drive(self.dm, None)
        self.eop_end = self.now - self.bit         # the SE0-to-J edge

    # --------------------------------------------------------- the protocol
    async def _send_data(self, toggle: int, data: bytes, what: str):
        crc = _crc16(data)
        if self.corrupt_next:
            crc, self.corrupt_next = bytes([crc[0] ^ 1, crc[1]]), False
        self.waiting = what
        self.log.append(f"DATA{toggle} {data.hex()}")
        await self._send(bytes([0x4B if toggle else 0xC3]) + data + crc)

    async def _handshake(self, pid: int):
        self.log.append({ACK: "ack", NAK: "nak", STALL: "stall"}[pid])
        await self._send(bytes([pid | (pid ^ 0xF) << 4]))

    def _request(self, s: bytes) -> bool:
        kind, req, value, length = s[0], s[1], s[2] | s[3] << 8, s[6] | s[7] << 8
        self.ep0_out, self.ep0_toggle = b"", 1
        if (kind, req, value) == (0x80, 6, 0x0100):
            self.ep0_out = DEVICE_DESC[:length]
        elif (kind, req) == (0x00, 5):
            self.new_addr = value
        elif (kind, req) == (0x00, 9):
            self.config = value
        else:
            return False
        return True

    async def run(self):
        token = None                               # (pid, endpoint) that this packet belongs to
        token_end = 0
        while True:
            while self._line() != "K":
                await self._clk()
                if self._line() == "0":
                    await self._receive()          # a reset or keep-alive that starts from idle
            start = self.now
            if self.waiting and (start - self.eop_end) / self.nominal < 2:
                self.errors.append("host answered less than 2 bit times after our EOP")
            bits = await self._receive()
            if not bits:
                token = None
                continue
            pid = sum(b << i for i, b in enumerate(bits[:4]))
            if [1 - b for b in bits[4:8]] != bits[:4]:
                self.errors.append("PID check bits wrong")
                continue
            body = bits[8:]
            if pid in (SETUP, IN, OUT):
                self.waiting = None
                if len(body) != 16 or not _crc_ok(body, 5, 0x05, 0x0C):
                    self.errors.append(f"bad token: {len(body)} bits or CRC5")
                    continue
                addr = sum(b << i for i, b in enumerate(body[:7]))
                ep = sum(b << i for i, b in enumerate(body[7:11]))
                token = (pid, ep) if addr == self.addr else None
                token_end = self.now
                if token is None:
                    continue
                self.log.append({SETUP: "SETUP", IN: "IN", OUT: "OUT"}[pid] + str(ep))
                if pid == IN:
                    if ep == 0:
                        await self._send_data(self.ep0_toggle, self.ep0_out[:8], "ep0")
                    elif ep == 1 and self.config and self.reports:
                        await self._send_data(self.ep1_toggle, self.reports[0], "ep1")
                    else:
                        await self._handshake(NAK)
            elif pid in (DATA0, DATA1):
                if token is None or token[0] == IN:
                    continue
                gap = (start - token_end) / self.nominal
                if not 2 <= gap <= 7.5:
                    self.errors.append(f"{gap:.1f} bit times between token and data")
                if len(body) % 8 or not _crc_ok(body, 16, 0x8005, 0x800D):
                    self.errors.append("bad CRC16 from the host")
                    continue
                data = bytes(sum(b << i for i, b in enumerate(body[j:j + 8])) for j in range(0, len(body) - 16, 8))
                ok = self._request(data) if token[0] == SETUP else True
                token = None
                await self._handshake(ACK if ok else STALL)
            elif pid == ACK:
                gap = (start - self.eop_end) / self.nominal
                if self.waiting is None:
                    self.errors.append("ACK without data to acknowledge")
                    continue
                if gap > 7.5:
                    self.errors.append(f"host ACK came {gap:.1f} bit times after our EOP")
                    continue
                if self.drop_next_ack:
                    self.drop_next_ack = False
                    continue
                if self.waiting == "ep0":
                    self.ep0_out, self.ep0_toggle = self.ep0_out[8:], self.ep0_toggle ^ 1
                    if self.new_addr is not None:
                        self.addr, self.new_addr = self.new_addr, None
                else:
                    self.reports.pop(0)
                    self.ep1_toggle ^= 1
                self.waiting = None
                self.log.append("ACKED")
            else:
                self.errors.append(f"unexpected PID {pid:#x}")
