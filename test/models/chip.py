"""Chip-level test bench helpers for tt_um_lolrekkles_protoemu.

- `PinBus`: owns ui_in[7:3] and uio_in. Each protocol pin P0..P19 can have an
  external driver (None = high impedance) and a pull-up/pull-down. Lines are
  wired-AND of everything driving them (open drain friendly), else the pull.
  `tie` connects two pins with a wire on the board.
- `HostLink`: SPI host (mode 0) bit-banging ui[0] SCK, ui[1] CS_n, ui[2] MOSI and
  reading uo[7] MISO, using the frame format in docs/host-interface.md.
- `Chip`: both, plus loading assembled programs onto engines.
"""
from __future__ import annotations

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

import pe_isa as isa

CLK_NS = 20


def as_int(sig) -> int:
    """Signal value as int, with X/Z read as 0 (outputs are unknown before reset)."""
    s = str(sig.value).lower().replace("x", "0").replace("z", "0")
    return int(s, 2) if s else 0


class PinBus:
    def __init__(self, dut):
        self.dut = dut
        self.ext: dict[int, int | None] = {}
        self.pull: dict[int, int] = {}
        self.net: dict[int, tuple[int, ...]] = {}   # pin -> every pin on the same wire
        self.host_bits = 0b010  # SCK=0, CS_n=1, MOSI=0
        self._task = None

    def drive(self, pin: int, value: int | None) -> None:
        self.ext[pin] = value
        self.update()

    def set_pull(self, pin: int, value: int) -> None:
        self.pull[pin] = value

    def tie(self, a: int, b: int) -> None:
        self.net[a] = self.net[b] = (a, b)

    def chip_out(self) -> tuple[int, int]:
        """(values, enables) the chip drives on P0..P19 (P8..P14 always enabled)."""
        uo = as_int(self.dut.uo_out)
        uio, oe = as_int(self.dut.uio_out), as_int(self.dut.uio_oe)
        return uio | (uo & 0x7F) << 8, oe | 0x7F << 8

    def level(self, pin: int) -> int:
        vals, en = self.chip_out()
        drivers = []
        net = self.net.get(pin, (pin,))
        for p in net:
            if (en >> p) & 1:
                drivers.append((vals >> p) & 1)
            e = self.ext.get(p)
            if e is not None:
                drivers.append(e)
        if drivers:
            return int(all(drivers))
        return max(self.pull.get(p, 0) for p in net)

    def update(self) -> None:
        uio = 0
        for p in range(8):
            uio |= self.level(p) << p
        ui = self.host_bits
        for p in range(15, 20):
            ui |= self.level(p) << (p - 12)
        self.dut.uio_in.value = uio
        self.dut.ui_in.value = ui

    async def _run(self):
        while True:
            await FallingEdge(self.dut.clk)
            self.update()

    def start(self):
        self._task = cocotb.start_soon(self._run())


class HostLink:
    def __init__(self, dut, bus: PinBus, half_period_clks: int = 4):
        self.dut = dut
        self.bus = bus
        self.hp = half_period_clks

    def _set(self, sck=None, cs_n=None, mosi=None):
        b = self.bus.host_bits
        if sck is not None:
            b = (b & ~1) | sck
        if cs_n is not None:
            b = (b & ~2) | cs_n << 1
        if mosi is not None:
            b = (b & ~4) | mosi << 2
        self.bus.host_bits = b
        self.bus.update()

    def miso(self) -> int:
        return (as_int(self.dut.uo_out) >> 7) & 1

    async def transfer(self, tx: list[int]) -> list[int]:
        clk = self.dut.clk
        await FallingEdge(clk)
        self._set(sck=0, cs_n=0)
        await ClockCycles(clk, 4)
        rx = []
        for byte in tx:
            r = 0
            for i in range(7, -1, -1):
                self._set(mosi=(byte >> i) & 1)
                await ClockCycles(clk, self.hp)
                r = r << 1 | self.miso()  # sampled just before the rising edge
                self._set(sck=1)
                await ClockCycles(clk, self.hp)
                self._set(sck=0)
            rx.append(r)
        await ClockCycles(clk, self.hp)
        self._set(cs_n=1, mosi=0)
        await ClockCycles(clk, 4)
        return rx

    async def write(self, addr: int, value: int) -> None:
        rx = await self.transfer([(addr >> 8) & 0x7F, addr & 0xFF] + list((value & 0xFFFF_FFFF).to_bytes(4, "big")))
        assert rx[0] == 0xA5, f"no sync byte from chip (got {rx[0]:#04x})"

    async def read(self, addr: int) -> int:
        rx = await self.transfer([0x80 | (addr >> 8) & 0x7F, addr & 0xFF, 0, 0, 0, 0, 0])
        assert rx[0] == 0xA5, f"no sync byte from chip (got {rx[0]:#04x})"
        return int.from_bytes(bytes(rx[3:7]), "big")


class Chip:
    def __init__(self, dut, spi_half_period: int = 4):
        self.dut = dut
        self.bus = PinBus(dut)
        self.host = HostLink(dut, self.bus, spi_half_period)
        self.run_mask = 0
        self.ne = self._engine_count(dut)

    @staticmethod
    def _engine_count(dut):
        """NE parameter of the chip, or None when the netlist has no parameters (gate level)."""
        for h in (dut, getattr(dut, "user_project", None)):
            try:
                return int(h.NE.value)
            except (AttributeError, TypeError, ValueError):
                continue
        return None

    def _check(self, e: int) -> None:
        # Engines past NE read as zeros, which can make a wrong test pass silently.
        assert self.ne is None or 0 <= e < self.ne, f"engine {e} does not exist (NE={self.ne})"

    async def reset(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, CLK_NS, unit="ns").start())
        d.ena.value = 1
        self.bus.update()
        d.rst_n.value = 0
        await ClockCycles(d.clk, 10)
        d.rst_n.value = 1
        self.bus.start()
        await ClockCycles(d.clk, 5)

    # --- engine helpers
    async def ewrite(self, e: int, off: int, v: int):
        self._check(e)
        await self.host.write(isa.engine_addr(e, off), v)

    async def eread(self, e: int, off: int) -> int:
        self._check(e)
        return await self.host.read(isa.engine_addr(e, off))

    async def load(self, e: int, image) -> None:
        for off, v in image.writes():
            await self.ewrite(e, off, v)

    async def start(self, engines: list[int]) -> None:
        """Restart and run the given engines on the same clock (others keep their state)."""
        for e in engines:
            self._check(e)
        mask = sum(1 << e for e in engines)
        self.run_mask |= mask
        await self.host.write(isa.G_CTRL, self.run_mask | mask << 8)

    async def stop(self, engines: list[int]) -> None:
        self.run_mask &= ~sum(1 << e for e in engines)
        await self.host.write(isa.G_CTRL, self.run_mask)

    async def push(self, e: int, word: int) -> None:
        """Push into engine e's TX FIFO, waiting while it is full."""
        while (await self.eread(e, isa.E_STATUS)) & (1 << 3):
            await ClockCycles(self.dut.clk, 50)
        await self.ewrite(e, isa.E_TXFIFO, word)

    async def pop(self, e: int, timeout_clks: int = 2_000_000) -> int:
        """Pop engine e's RX FIFO, waiting until it has data."""
        waited = 0
        while (await self.eread(e, isa.E_STATUS)) & (1 << 12):
            await ClockCycles(self.dut.clk, 100)
            waited += 600
            assert waited < timeout_clks, "timed out waiting for RX data"
        return await self.eread(e, isa.E_RXFIFO)

    async def status(self, e: int) -> int:
        return await self.eread(e, isa.E_STATUS)
