"""Independent CAN bus model: a wired-AND bus (dominant 0 wins) with other nodes.

Written from the CAN 2.0A frame format: SOF, 11-bit identifier (MSB first), RTR,
IDE, r0, 4-bit DLC, data, CRC-15, CRC delimiter, ACK slot, ACK delimiter, EOF.
Bit stuffing (a complement after 5 equal bits) applies from SOF to the CRC. The
CRC is checked by polynomial division (x^15+x^14+x^10+x^8+x^7+x^4+x^3+1).

`CanBus` owns the chip's RXD pin: every clock RXD = chip TXD AND every node.
`CanNode` hard-synchronises on the falling edge of SOF and samples each bit at
70% of the bit time. It can transmit its own frame in the same slot (and drops
out when it loses arbitration) and it ACKs every frame whose CRC is correct.
"""
from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

GEN = 0b1100010110011001   # x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1


def crc_ok(bits: list[int]) -> bool:
    """Message bits followed by their 15 CRC bits divide exactly by the generator."""
    rem = 0
    for b in bits:
        rem = (rem << 1) | b
        if rem >> 15:
            rem ^= GEN
    return rem == 0


def stuffed(bits: list[int]) -> list[int]:
    out, prev, n = [], None, 0
    for b in bits:
        out.append(b)
        n = n + 1 if b == prev else 1
        prev = b
        if n == 5:
            out.append(1 - b)
            prev, n = 1 - b, 1
    return out


class CanBus:
    def __init__(self, clk, chip_level, drive, txd: int, rxd: int):
        self.clk, self.chip_level, self.drive = clk, chip_level, drive
        self.txd, self.rxd = txd, rxd
        self.nodes: list[CanNode] = []
        self.value = 1

    def level(self) -> int:
        v = self.chip_level(self.txd)
        for n in self.nodes:
            v &= n.out
        return v

    async def run(self):
        while True:
            self.value = self.level()
            self.drive(self.rxd, self.value)
            await RisingEdge(self.clk)


class CanNode:
    def __init__(self, bus: CanBus, bit_clks: int, ack: bool = True):
        self.bus, self.tb, self.ack = bus, bit_clks, ack
        self.out = 1
        self.tx_frame: list[int] | None = None     # stuffed SOF..CRC of a frame to send
        self.received: list[tuple[int, bytes]] = []
        self.lost_arbitration = False
        self.sent = False
        self.errors: list[str] = []
        bus.nodes.append(self)

    def queue(self, ident: int, data: bytes) -> None:
        bits = [0] + [(ident >> i) & 1 for i in range(10, -1, -1)] + [0, 0, 0]
        bits += [(len(data) >> i) & 1 for i in range(3, -1, -1)]
        for byte in data:
            bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
        crc = 0
        for b in bits:     # CRC register form, only to build our own frame
            nxt = b ^ ((crc >> 14) & 1)
            crc = (crc << 1) & 0x7FFF
            if nxt:
                crc ^= 0x4599
        bits += [(crc >> i) & 1 for i in range(14, -1, -1)]
        self.tx_frame = stuffed(bits)

    async def run(self):
        while True:
            # bus idle: wait for SOF (bus goes dominant)
            while self.bus.value == 1:
                await RisingEdge(self.bus.clk)
            await self._frame()
            # interframe: wait for 11 recessive bit times
            idle = 0
            while idle < 11 * self.tb:
                await RisingEdge(self.bus.clk)
                idle = idle + 1 if self.bus.value == 1 else 0

    async def _frame(self):
        tb, sp = self.tb, (7 * self.tb) // 10
        tx = list(self.tx_frame) if self.tx_frame else None
        transmitting = tx is not None
        raw: list[int] = []           # destuffed bits
        prev, run, k = None, 0, 0
        need = None                   # destuffed length of SOF..CRC once DLC is known
        while True:
            if transmitting:
                self.out = tx[k] if k < len(tx) else 1
            await ClockCycles(self.bus.clk, sp)
            b = self.bus.value
            if transmitting and k < len(tx) and tx[k] == 1 and b == 0:
                transmitting, self.out = False, 1
                self.lost_arbitration = True
            if run == 5:              # stuff bit
                if b == prev:
                    self.errors.append("stuff error")
                    self.out = 1
                    return
                prev, run = b, 1
            else:
                raw.append(b)
                run = run + 1 if b == prev else 1
                prev = b
            k += 1
            if len(raw) == 19 and need is None:
                dlc = int("".join(map(str, raw[15:19])), 2)
                need = 19 + 8 * min(dlc, 8) + 15
            await ClockCycles(self.bus.clk, tb - sp)
            if need is not None and len(raw) == need:
                break
        if run == 5:                  # the CRC's last 5 bits were equal: a stuff bit follows
            if transmitting:
                self.out = tx[k] if k < len(tx) else 1
            await ClockCycles(self.bus.clk, tb)
        self.out = 1
        if transmitting:
            self.sent = True
            self.tx_frame = None
        ok = crc_ok(raw)
        # CRC delimiter
        await ClockCycles(self.bus.clk, tb)
        # ACK slot
        if ok and self.ack and not transmitting:
            self.out = 0
        await ClockCycles(self.bus.clk, tb)
        self.out = 1
        if ok:
            ident = int("".join(map(str, raw[1:12])), 2)
            dlc = int("".join(map(str, raw[15:19])), 2)
            data = bytes(int("".join(map(str, raw[19 + 8 * i:27 + 8 * i])), 2) for i in range(min(dlc, 8)))
            self.received.append((ident, data))
        else:
            self.errors.append("CRC error")
