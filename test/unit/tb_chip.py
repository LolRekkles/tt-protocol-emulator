"""Chip-level tests: the full tt_um_lolrekkles_protoemu top, programmed only through
its 4-pin SPI host link, running the example programs in programs/ against
independent bus models (test/models). One cocotb test per behaviour.
"""
import random
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout

import drivers as drv
import pe_isa as isa
from models.chip import Chip
from models.can_bus import CanBus, CanNode
from models.i2c_controller import I2cController
from models.i2c_target import I2cTarget
from models.jtag_tap import JtagTap
from models.onewire_device import OneWireDevice
from models.ps2_device import Ps2Device
from models.swd_target import SwdTarget
from models.spi_device import SpiDevice
from models.uart_model import uart_receive, uart_send
from models.usb_keyboard import DEVICE_DESC, UsbKeyboard
from pasm import assemble_file

PROG = Path(__file__).resolve().parents[2] / "programs"


def prog(name: str, **defines):
    return assemble_file(PROG / f"{name}.pasm", defines)


async def chip_up(dut, **kw) -> Chip:
    c = Chip(dut, **kw)
    await c.reset()
    return c


def uo_bit(dut, i):
    return lambda: (int(dut.uo_out.value) >> i) & 1


# ------------------------------------------------------------------ host link
@cocotb.test()
async def host_link_registers(dut):
    """ID, capabilities, scratch read/write, host event set/clear, sync byte."""
    c = await chip_up(dut)
    assert await c.host.read(isa.G_ID) == isa.CHIP_ID
    caps = await c.host.read(isa.G_CAPS)
    assert caps & 0xF == int(dut.NE.value), f"caps {caps:#x}"
    for v in (0xDEADBEEF, 0x00000000, 0xFFFFFFFF, 0x12345678):
        await c.host.write(isa.G_SCRATCH, v)
        assert await c.host.read(isa.G_SCRATCH) == v
    await c.host.write(isa.G_EVENTS, 0x00A5)          # set 0xA5
    assert await c.host.read(isa.G_EVENTS) == 0xA5
    await c.host.write(isa.G_EVENTS, 0x2100)          # clear 0x21
    assert await c.host.read(isa.G_EVENTS) == 0x84
    # engine register round trip and unmapped page reads 0
    await c.ewrite(0, isa.E_CLKDIV, 0x1234)
    assert await c.eread(0, isa.E_CLKDIV) == 0x1234
    assert await c.host.read(0x7F00) == 0


@cocotb.test()
async def host_link_slow_and_fast_sck(dut):
    """The link works from clk/8 to clk/64."""
    c = await chip_up(dut)
    for hp in (4, 8, 32):
        c.host.hp = hp
        await c.host.write(isa.G_SCRATCH, 0xA5A50000 | hp)
        assert await c.host.read(isa.G_SCRATCH) == 0xA5A50000 | hp


# ---------------------------------------------------------------------- UART
async def uart_tx_case(dut, c: Chip, clkdiv: int, data: list[int]):
    img = prog("uart_tx", CLKDIV=clkdiv)
    await c.load(0, img)
    await c.start([0])
    got = []

    async def rx():
        for _ in data:
            got.append(await uart_receive(dut.clk, uo_bit(dut, 0), 2 * clkdiv, timeout_clks=200 * clkdiv))
    t = cocotb.start_soon(rx())
    for b in data:
        await c.push(0, drv.uart_tx_word(b))
    await t
    assert got == data, f"sent {data} got {got}"


@cocotb.test()
async def uart_tx_115200(dut):
    c = await chip_up(dut)
    await uart_tx_case(dut, c, 217, [0x55, 0xA5, 0x00, 0xFF, 0x80, 0x01, 0x3C])


@cocotb.test()
async def uart_tx_1mbaud(dut):
    c = await chip_up(dut)
    await uart_tx_case(dut, c, 25, [random.Random(3).randrange(256) for _ in range(12)])


async def uart_rx_case(dut, c: Chip, name: str, clkdiv: int, data: list[int], cpb: int | None = None):
    img = prog(name, CLKDIV=clkdiv)
    await c.load(1, img)
    await c.start([1])
    c.bus.drive(15, 1)
    await ClockCycles(dut.clk, 50)
    cpb = cpb or 8 * clkdiv
    got = []
    for b in data:
        await uart_send(dut.clk, lambda v: c.bus.drive(15, v), cpb, b)
        got.append(drv.uart_rx_byte(await c.pop(1)))
    assert got == data, f"sent {data} got {got}"


@cocotb.test()
async def uart_rx_115200(dut):
    c = await chip_up(dut)
    await uart_rx_case(dut, c, "uart_rx", 54, [0x55, 0xA5, 0x00, 0xFF, 0x0F, 0xC3])


@cocotb.test()
async def uart_rx_115200_at_33mhz(dut):
    """At 33.3 MHz a 115200 baud bit is 289 clocks; the receiver runs at 8 x 36 = 288."""
    c = await chip_up(dut)
    await uart_rx_case(dut, c, "uart_rx", 36, [0x55, 0xA5, 0x00, 0xFF, 0x0F, 0xC3], cpb=289)


@cocotb.test()
async def uart_rx_framing_error_sets_event(dut):
    c = await chip_up(dut)
    await c.load(1, prog("uart_rx", CLKDIV=10))
    await c.start([1])
    c.bus.drive(15, 1)
    await ClockCycles(dut.clk, 50)
    await uart_send(dut.clk, lambda v: c.bus.drive(15, v), 80, 0x42, bad_stop=True)
    await ClockCycles(dut.clk, 200)
    assert (await c.host.read(isa.G_EVENTS)) & 0x80, "framing error must set event 7"
    await c.host.write(isa.G_EVENTS, 0x8000)
    await uart_send(dut.clk, lambda v: c.bus.drive(15, v), 80, 0x99)
    words = [await c.pop(1), await c.pop(1)]
    assert drv.uart_rx_byte(words[1]) == 0x99


@cocotb.test()
async def uart_rx_lut_glitch_filter(dut):
    """1-clock glitches on RX break the plain receiver's frames but not the LUT-filtered one."""
    c = await chip_up(dut)
    await c.load(1, prog("uart_rx_filtered", CLKDIV=10))
    await c.start([1])
    c.bus.drive(15, 1)
    await ClockCycles(dut.clk, 50)
    cpb = 80
    data = [0x5A, 0xFF, 0x00, 0x81]
    got = []
    for b in data:
        bits = [0] + [(b >> i) & 1 for i in range(8)] + [1, 1]
        for bit in bits:
            for clk_i in range(cpb):
                glitch = clk_i in (13, 47) and bit == 1 or clk_i == 30 and bit == 0
                c.bus.drive(15, bit ^ int(glitch))
                await RisingEdge(dut.clk)
        c.bus.drive(15, 1)
        got.append(drv.uart_rx_byte(await c.pop(1)))
    assert got == data, f"sent {data} got {got}"


# ----------------------------------------------------------------------- SPI
async def spi_case(dut, c: Chip, mode: int, clkdiv: int, frames: list[list[int]]):
    img = prog("spi_ctrl", CPOL=mode >> 1, CPHA=mode & 1, CLKDIV=clkdiv)
    await c.load(0, img)
    for p in (16,):
        c.bus.drive(p, 0)
    dev = SpiDevice(dut.clk, c.bus.level, c.bus.drive, sck=9, cs=10, mosi=11, miso=16, mode=mode)
    rng = random.Random(mode)
    replies = [[rng.randrange(256) for _ in f] for f in frames]
    for r in replies:
        dev.reply += r
    cocotb.start_soon(dev.run())
    await c.start([0])
    got = []
    for f in frames:
        for w in drv.spi_frame(f):
            await c.push(0, w)
        for _ in f:
            got.append(drv.spi_rx_byte(await c.pop(0)))
    await ClockCycles(dut.clk, 20 * clkdiv)
    assert dev.errors == [], dev.errors
    assert dev.frames == frames, f"mode {mode}: device saw {dev.frames}, sent {frames}"
    assert got == [b for r in replies for b in r], f"mode {mode}: controller read {got}"
    # 4 ticks per bit -> SCK half period = 2 * clkdiv clocks
    gaps = {b - a for a, b in zip(dev.edges, dev.edges[1:]) if b - a < 4 * clkdiv}
    assert gaps == {2 * clkdiv}, f"SCK half periods {gaps}"


@cocotb.test()
async def spi_mode0(dut):
    c = await chip_up(dut)
    await spi_case(dut, c, 0, 3, [[0x9F, 0x00, 0x00], [0xA5]])


@cocotb.test()
async def spi_mode1(dut):
    c = await chip_up(dut)
    await spi_case(dut, c, 1, 3, [[0x12, 0x34]])


@cocotb.test()
async def spi_mode2(dut):
    c = await chip_up(dut)
    await spi_case(dut, c, 2, 4, [[0xF0, 0x0F, 0xAA]])


@cocotb.test()
async def spi_mode3(dut):
    c = await chip_up(dut)
    await spi_case(dut, c, 3, 2, [[0xC3], [0x01, 0x80]])


# ----------------------------------------------------------------------- I2C
# I2C-bus spec minimums (UM10204 table 10), in 20 ns clocks
I2C_T = {100: (235, 200), 400: (65, 30)}  # (t_LOW >= 4.7/1.3 us, t_HIGH >= 4.0/0.6 us)


async def i2c_setup(dut, clkdiv: int, d: int, stretch: int = 0, timeout: int | None = None):
    c = await chip_up(dut)
    c.bus.set_pull(0, 1)
    c.bus.set_pull(1, 1)
    defines = {"CLKDIV": clkdiv, "D": d}
    img = prog("i2c_ctrl", **defines)
    if timeout is not None:
        img.timeout = timeout
    await c.load(1, img)
    tick = clkdiv
    t_low, t_high = I2C_T[100 if clkdiv >= 20 else 400]
    tgt = I2cTarget(dut.clk, c.bus.level, c.bus.drive, sda=0, scl=1, addr=0x50, stretch_clks=stretch,
                    t_low_min=t_low, t_high_min=t_high)
    cocotb.start_soon(tgt.run())
    await c.start([1])
    return c, tgt, tick


async def i2c_txn(c: Chip, words: list[int], n_results: int) -> list[tuple[int, bool]]:
    for w in words:
        await c.push(1, w)
    return [drv.i2c_result(await c.pop(1, timeout_clks=20_000_000)) for _ in range(n_results)]


async def i2c_write_then_read(c: Chip, tgt: I2cTarget):
    # write 3 bytes at register 0x10
    r = await i2c_txn(c, [drv.I2C_START, drv.i2c_write(0xA0), drv.i2c_write(0x10), drv.i2c_write(0xDE),
                          drv.i2c_write(0xAD), drv.i2c_write(0xBE), drv.I2C_STOP], 5)
    assert all(ack for _, ack in r), f"write not acked: {r}"
    assert [b for b, _ in r] == [0xA0, 0x10, 0xDE, 0xAD, 0xBE], "SDA readback differs from sent (arbitration)"
    assert tgt.mem[0x10:0x13] == [0xDE, 0xAD, 0xBE]
    # set pointer, repeated START, read 3 bytes (ACK, ACK, NACK)
    r = await i2c_txn(c, [drv.I2C_START, drv.i2c_write(0xA0), drv.i2c_write(0x10), drv.I2C_START,
                          drv.i2c_write(0xA1), drv.i2c_read(True), drv.i2c_read(True), drv.i2c_read(False),
                          drv.I2C_STOP], 6)
    assert [b for b, _ in r[3:]] == [0xDE, 0xAD, 0xBE], f"read {r}"
    assert [a for _, a in r] == [True, True, True, True, True, False]
    assert tgt.log.count("S") == 3 and tgt.log.count("P") == 2, tgt.log


@cocotb.test()
async def i2c_100khz_write_read(dut):
    c, tgt, tick = await i2c_setup(dut, 25, 9)
    await i2c_write_then_read(c, tgt)
    assert tgt.errors == [], tgt.errors
    periods = [b - a for a, b in zip(tgt.scl_rises, tgt.scl_rises[1:])]
    assert min(periods) == 20 * tick, f"bit period {min(periods)} clocks"
    assert 50e6 / min(periods) <= 100_000, "SCL faster than 100 kHz"


@cocotb.test()
async def i2c_400khz_with_clock_stretching(dut):
    c, tgt, tick = await i2c_setup(dut, 6, 10, stretch=300)
    await i2c_write_then_read(c, tgt)
    assert tgt.errors == [], tgt.errors
    # (rise-to-rise right after a stretch is shorter by design: the controller sees SCL
    #  high mid-tick; t_HIGH/t_LOW minimums are still checked by the target model)
    st = await c.status(1)
    assert not st & (1 << 20), "stretching within the timeout must not set the sticky timeout bit"


@cocotb.test()
async def i2c_nack_and_stuck_bus_timeout(dut):
    c, tgt, tick = await i2c_setup(dut, 6, 10, timeout=200)
    r = await i2c_txn(c, [drv.I2C_START, drv.i2c_write(0xB0), drv.I2C_STOP], 1)
    assert r == [(0xB0, False)], f"wrong address must be NACKed, got {r}"
    periods = [b - a for a, b in zip(tgt.scl_rises, tgt.scl_rises[1:])]
    assert min(periods) == 21 * tick and 50e6 / min(periods) <= 400_000, f"bit period {min(periods)} clocks"
    assert tgt.errors == [], tgt.errors
    assert not (await c.status(1)) & (1 << 20)
    # a target holding SCL low forever: the controller must not hang
    c.bus.drive(1, 0)
    await c.push(1, drv.I2C_START)
    await c.push(1, drv.i2c_write(0xA0))
    await ClockCycles(dut.clk, 30_000)
    assert (await c.status(1)) & (1 << 20), "stuck SCL must set the sticky timeout bit"
    c.bus.drive(1, None)


# --------------------------------------------------------------- I2C target
class I2cRegisterFile:
    """Host firmware for i2c_target: a 256-byte register file (first byte written = pointer).
    Answers every event the engine pushes with exactly one command word."""

    def __init__(self, c: Chip, e: int):
        self.c, self.e = c, e
        self.mem, self.ptr = [0] * 256, 0
        self.events: list[tuple[str, int, bool]] = []

    async def run(self):
        mode, first = "", False
        while True:
            kind, v, ack = drv.i2ct_event(await self.c.pop(self.e, timeout_clks=1 << 40))
            self.events.append((kind, v, ack))
            if kind == "write":
                mode, first, reply = "write", True, drv.i2ct_receive()
            elif kind == "read":
                mode, reply = "read", self._next()
            elif mode == "write":
                if first:
                    self.ptr, first = v, False
                else:
                    self.mem[self.ptr] = v
                    self.ptr = (self.ptr + 1) & 0xFF
                reply = drv.i2ct_receive()
            else:
                reply = self._next() if ack else drv.i2ct_receive(False)
            await self.c.push(self.e, reply)

    def _next(self) -> int:
        b = self.mem[self.ptr]
        self.ptr = (self.ptr + 1) & 0xFF
        return drv.i2ct_send(b)


async def i2c_target_up(dut, c: Chip, e: int, addr: int) -> I2cRegisterFile:
    c.bus.set_pull(2, 1)
    c.bus.set_pull(3, 1)
    await c.load(e, prog("i2c_target"))
    await c.start([e])
    await c.ewrite(e, isa.E_Y, drv.i2ct_address(addr))
    return I2cRegisterFile(c, e)


async def i2c_target_case(dut, t_low: int, t_high: int, t_su_dat: int):
    c = await chip_up(dut)
    regs = await i2c_target_up(dut, c, 0, 0x42)
    cocotb.start_soon(regs.run())
    m = I2cController(dut.clk, c.bus.level, c.bus.drive, sda=2, scl=3, t_low=t_low, t_high=t_high, t_su_dat=t_su_dat)
    cocotb.start_soon(m.watch())
    # someone else's address, one bit away from ours, both directions: no ACK, no event
    for other in (0x43 << 1, 0x02 << 1 | 1, 0x62 << 1):
        await m.start()
        assert not await m.write(other), f"answered to address {other >> 1:#x}"
        await m.stop()
    assert regs.events == []
    # write four bytes at 0x10
    await m.start()
    for b in (0x84, 0x10, 0xDE, 0x00, 0xFF, 0xA5):
        assert await m.write(b), f"byte {b:#x} not acked"
    await m.stop()
    # set the pointer, repeated START, read them back (NACK the last)
    await m.start()
    assert await m.write(0x84) and await m.write(0x10)
    await m.start()
    assert await m.write(0x85)
    got = [await m.read(ack=i < 3) for i in range(4)]
    await m.stop()
    assert got == [0xDE, 0x00, 0xFF, 0xA5], [hex(b) for b in got]
    assert regs.mem[0x10:0x14] == got
    # a STOP and a repeated START in the middle of a byte must not confuse the next transfer
    await m.start()
    assert await m.write(0x84)
    for b in (1, 0, 1):
        await m.bit(b)
    await m.stop()
    await m.start()
    for b in (1, 0, 0):                      # half of our address, then START again
        await m.bit(b)
    await m.start()
    assert await m.write(0x84) and await m.write(0x11)
    await m.start()
    assert await m.write(0x85)
    assert await m.read(ack=False) == 0x00
    await m.stop()
    assert m.errors == [], m.errors[:5]
    assert m.stretched > 0, "the host is slower than the bus, so SCL must have been stretched"


@cocotb.test()
async def i2c_target_100khz(dut):
    await i2c_target_case(dut, t_low=235, t_high=200, t_su_dat=13)      # 4.7 us, 4.0 us, 250 ns


@cocotb.test()
async def i2c_target_400khz_at_33mhz_cycles(dut):
    # the 400 kHz minimums counted in 30 ns clocks: 1.3 us, 0.6 us, 100 ns
    await i2c_target_case(dut, t_low=44, t_high=20, t_su_dat=4)


@cocotb.test()
async def i2c_chip_talks_to_itself(dut):
    """Engine 1 is the controller, engine 2 the target, on one bus wired outside the chip."""
    c = await chip_up(dut)
    c.bus.tie(0, 2)
    c.bus.tie(1, 3)
    regs = await i2c_target_up(dut, c, 2, 0x50)
    await c.load(1, prog("i2c_ctrl", CLKDIV=6, D=10))
    await c.ewrite(1, isa.E_TIMEOUT, 60_000)     # the target stretches while the host answers it
    await c.start([1])

    async def serve(n: int):
        """Answer `n` target events, interleaved with the controller's words (one host link)."""
        for _ in range(n):
            kind, v, ack = drv.i2ct_event(await c.pop(2))
            regs.events.append((kind, v, ack))
            await c.push(2, drv.i2ct_send(0xC3) if kind == "read" else drv.i2ct_receive(ack))

    for w in (drv.I2C_START, drv.i2c_write(0xA0), drv.i2c_write(0x5A)):
        await c.push(1, w)
    await serve(2)
    for w in (drv.I2C_START, drv.i2c_write(0xA1), drv.i2c_read(False), drv.I2C_STOP):
        await c.push(1, w)
    await serve(2)
    r = [drv.i2c_result(await c.pop(1)) for _ in range(4)]
    assert r == [(0xA0, True), (0x5A, True), (0xA1, True), (0xC3, False)], r
    assert regs.events == [("write", 0x50, True), ("byte", 0x5A, True), ("read", 0x50, True), ("byte", 0xC3, False)]


# -------------------------------------------------------------------- WS2812
@cocotb.test()
async def ws2812_bits(dut):
    c = await chip_up(dut)
    await c.load(1, prog("ws2812"))
    await c.start([1])
    leds = [(0xFF, 0x00, 0x81), (0x12, 0x34, 0x56)]
    highs, lows = [], []

    async def capture(nbits):
        line = uo_bit(dut, 4)
        while line() == 0:
            await RisingEdge(dut.clk)
        for _ in range(nbits):
            h = l_ = 0
            while line() == 1:
                h += 1
                await RisingEdge(dut.clk)
            while line() == 0 and l_ < 200:
                l_ += 1
                await RisingEdge(dut.clk)
            highs.append(h)
            lows.append(l_)
    t = cocotb.start_soon(capture(48))
    for r, g, b in leds:
        await c.push(1, drv.ws2812_word(r, g, b))
    await with_timeout(t, 2, "ms")  # fail fast instead of hanging
    bits = [1 if h > 30 else 0 for h in highs]
    exp = []
    for r, g, b in leds:
        v = g << 16 | r << 8 | b
        exp += [(v >> (23 - i)) & 1 for i in range(24)]
    assert bits == exp
    ns = lambda clks: clks * 20  # noqa: E731
    for bit, h, l_ in zip(bits[:-1], highs, lows):
        if bit:
            assert 650 <= ns(h) <= 950 and 300 <= ns(l_) <= 600, (h, l_)
        else:
            assert 250 <= ns(h) <= 550 and 700 <= ns(l_) <= 1000, (h, l_)


# --------------------------------------------------------------- quadrature
@cocotb.test()
async def quadrature_counts_both_directions(dut):
    c = await chip_up(dut)
    await c.load(0, prog("quadrature"))
    await c.start([0])
    seq = [(0, 0), (1, 0), (1, 1), (0, 1)]   # A leads B: forward
    state = 0
    c.bus.drive(17, 0)
    c.bus.drive(18, 0)

    async def step(d):
        nonlocal state
        state = (state + d) % 4
        a, b = seq[state]
        c.bus.drive(17, a)
        c.bus.drive(18, b)
        await ClockCycles(dut.clk, 37)

    for _ in range(10):
        await step(+1)
    x = await c.eread(0, isa.E_X)
    assert x == 10, f"10 forward steps, X={x}"
    for _ in range(25):
        await step(-1)
    x = await c.eread(0, isa.E_X)
    assert x == (-15) & 0xFFFF_FFFF, f"then 25 back, X={x:#x}"


# ---------------------------------------------------------------- SPI target
@cocotb.test()
async def spi_target_mode0(dut):
    """The chip as an SPI *peripheral*: a test controller clocks bytes in and out."""
    c = await chip_up(dut)
    await c.load(1, prog("spi_target"))
    c.bus.drive(17, 0)
    c.bus.drive(18, 1)                      # CS_n idle high before the engine starts
    c.bus.drive(19, 0)
    await c.start([1])                      # restart clears the FIFOs, so queue replies after it
    for w in (0x3C, 0xC3, 0x5A):
        await c.ewrite(1, isa.E_TXFIFO, drv.spi_target_reply(w))
    await ClockCycles(dut.clk, 20)
    hp = 10
    sent, miso = [0x9F, 0x01, 0xFE], []
    c.bus.drive(18, 0)
    await ClockCycles(dut.clk, hp)
    for byte in sent:
        r = 0
        for i in range(7, -1, -1):
            c.bus.drive(19, (byte >> i) & 1)
            await ClockCycles(dut.clk, hp)
            r = r << 1 | uo_bit(dut, 5)()
            c.bus.drive(17, 1)
            await ClockCycles(dut.clk, hp)
            c.bus.drive(17, 0)
        miso.append(r)
    await ClockCycles(dut.clk, hp)
    c.bus.drive(18, 1)
    got = [drv.spi_rx_byte(await c.pop(1)) for _ in sent]
    assert got == sent, f"target received {got}"
    assert miso == [0x3C, 0xC3, 0x5A], f"controller received {miso}"


# -------------------------------------------------------------- concurrency
@cocotb.test()
async def uart_and_spi_concurrently(dut):
    """UART TX on engine 0 and SPI mode 0 on engine 1, started on the same clock."""
    c = await chip_up(dut)
    await c.load(0, prog("uart_tx", CLKDIV=25))
    spi = prog("spi_ctrl", CPOL=0, CPHA=0, CLKDIV=3)
    await c.load(1, spi)
    c.bus.drive(16, 0)
    dev = SpiDevice(dut.clk, c.bus.level, c.bus.drive, sck=9, cs=10, mosi=11, miso=16, mode=0)
    dev.reply = [0x11, 0x22, 0x33, 0x44]
    cocotb.start_soon(dev.run())
    await c.host.write(isa.G_CTRL, 0b11 | 0b11 << 8)
    c.run_mask = 0b11
    uart_data = [0xDE, 0xAD, 0xBE, 0xEF]
    got = []

    async def rx():
        for _ in uart_data:
            got.append(await uart_receive(dut.clk, uo_bit(dut, 0), 50, timeout_clks=20000))
    t = cocotb.start_soon(rx())
    for b in uart_data:
        await c.ewrite(0, isa.E_TXFIFO, b)
    for w in drv.spi_frame([0xCA, 0xFE, 0xBA, 0xBE]):
        await c.push(1, w)
    spi_rx = [drv.spi_rx_byte(await c.pop(1)) for _ in range(4)]
    await t
    assert got == uart_data
    assert dev.frames == [[0xCA, 0xFE, 0xBA, 0xBE]] and spi_rx == [0x11, 0x22, 0x33, 0x44]


# ----------------------------------------------------- sleep (energy track)
@cocotb.test()
async def uart_rx_sleeps_until_start_bit(dut):
    """With .sleep the RX engine is inactive (asleep) while the line idles,
    wakes on the start-bit edge and still receives correctly."""
    c = await chip_up(dut)
    await c.load(1, prog("uart_rx", CLKDIV=54))
    await c.start([1])
    c.bus.drive(15, 1)
    await ClockCycles(dut.clk, 2000)
    assert (await c.host.read(isa.G_ACTIVE)) & 0b10 == 0, "engine 1 should be asleep on an idle line"
    active_clks = 0
    total = 0

    async def count():
        nonlocal active_clks, total
        while True:
            await RisingEdge(dut.clk)
            total += 1
            active_clks += (int(dut.g_eng[1].u_eng.active.value))
    counter = cocotb.start_soon(count())
    for b in (0x48, 0x69):
        await uart_send(dut.clk, lambda v: c.bus.drive(15, v), 432, b)
        await ClockCycles(dut.clk, 3000)
    got = [drv.uart_rx_byte(await c.pop(1)) for _ in range(2)]
    counter.cancel()
    assert got == [0x48, 0x69]
    dut._log.info(f"RX engine active {active_clks}/{total} clocks ({100 * active_clks / total:.1f}%)")
    assert active_clks < 0.75 * total


# ------------------------------------------------------------- board driver
@cocotb.test()
async def host_driver_runs_uart_tx(dut):
    """host/protoemu.py, the driver meant for the demo board, checks the chip, loads
    uart_tx and pushes bytes through the real host link (driver runs in a thread)."""
    import sys
    from cocotb._bridge import bridge, resume   # cocotb 2.0's thread bridge
    sys.path.insert(0, str(PROG.parent / "host"))
    import protoemu

    c = await chip_up(dut)

    class Link:
        def transfer(self, tx):
            return resume(c.host.transfer)(tx)

    chip = protoemu.ProtoEmu(Link())
    image = prog("uart_tx", CLKDIV=25).to_json()
    data = list(b"Hi!")
    got = []

    async def rx():
        for _ in data:
            got.append(await uart_receive(dut.clk, uo_bit(dut, 0), 50, timeout_clks=200_000))
    t = cocotb.start_soon(rx())

    def host_side():
        assert chip.check() == 3
        chip.load(0, image)
        chip.start([0])
        for b in data:
            chip.push(0, b)
    await bridge(host_side)()
    await t
    assert got == data, got


# ---------------------------------------------------------------------- JTAG
async def jtag_scan(c: Chip, e: int, tms: list[int], tdi: list[int]) -> list[int]:
    """Run one scan on the jtag program; returns the TDO bit of every TCK cycle."""
    assert len(tms) < 96, "keep scans within the RX FIFO (3 result words)"
    for w in drv.jtag_words(tms, tdi):
        await c.push(e, w)
    words = [await c.pop(e) for _ in range(drv.jtag_result_words(len(tms)))]
    return drv.jtag_tdo(words, len(tms))


@cocotb.test()
async def jtag_idcode_and_bypass(dut):
    """JTAG host on engine 2: reset the TAP, read IDCODE, then select BYPASS."""
    c = await chip_up(dut)
    c.bus.set_pull(15, 1)                   # TDO released between shifts
    idcode = 0x1BA0_0477
    tap = JtagTap(dut.clk, c.bus.level, c.bus.drive, tck=12, tms=13, tdi=14, tdo=15, idcode=idcode)
    cocotb.start_soon(tap.run())
    await c.load(2, prog("jtag"))
    await c.start([2])

    # Test-Logic-Reset, Run-Test/Idle, Select-DR, Capture-DR, Shift-DR x32, Update-DR, Idle
    tms = [int(b) for b in "11111" + "0100" + "0" * 31 + "1" + "10"]
    tdo = await jtag_scan(c, 2, tms, [0] * len(tms))
    got = sum(b << i for i, b in enumerate(tdo[9:41]))
    assert got == idcode, f"IDCODE {got:#010x}"
    assert tap.state == "RTI", tap.state

    # load BYPASS (IR = 1111): Select-DR, Select-IR, Capture-IR, Shift-IR x4, Update-IR, Idle
    tms = [int(b) for b in "1100" + "0001" + "10"]
    tdi = [0, 0, 0, 0, 1, 1, 1, 1, 0, 0]
    tdo = await jtag_scan(c, 2, tms, tdi)
    assert tdo[4:8] == [1, 0, 0, 0], f"captured IR {tdo[4:8]} (must be 0b0001)"
    assert tap.ir == 0b1111, tap.ir

    # BYPASS is one bit long: TDO is TDI one cycle late, after a captured 0
    pattern = [1, 0, 1, 1, 0, 0, 1, 0]
    tms = [int(b) for b in "100" + "0000000" + "1" + "10"]
    tdi = [0, 0, 0] + pattern + [0, 0]
    tdo = await jtag_scan(c, 2, tms, tdi)
    assert tdo[3:11] == [0] + pattern[:-1], f"bypass TDO {tdo[3:11]}"
    assert tap.state == "RTI", tap.state

    # scans that exactly fill their TX words (16 cycles each) and RX words (32), back to back
    for cycles in (16, 32, 64, 33, 32):
        n = cycles - 6                          # path: 3 cycles in, n shifts, 2 out, 1 idle
        pattern = [random.getrandbits(1) for _ in range(n)]
        tms = [1, 0, 0] + [0] * (n - 1) + [1] + [1, 0, 0]
        tdo = await jtag_scan(c, 2, tms, [0, 0, 0] + pattern + [0, 0, 0])
        assert len(tms) == cycles and tdo[3:3 + n] == [0] + pattern[:-1], (cycles, tdo)
        assert tap.state == "RTI", (cycles, tap.state)


# ----------------------------------------------------------------------- SWD
async def swd_drive(c: Chip, e: int, bits: list[int]) -> None:
    for w in drv.swd_drive(bits):
        await c.push(e, w)


async def swd_sample(c: Chip, e: int, cycles: int) -> list[int]:
    await c.push(e, drv.swd_read(cycles)[0])
    return drv.swd_bits([await c.pop(e) for _ in range(drv.swd_read_words(cycles))], cycles)


async def swd_transfer(c: Chip, e: int, apndp: int, rnw: int, addr: int, value: int = 0,
                       request: list[int] | None = None) -> tuple[int, int | None]:
    """One SWD transfer; returns (ACK, read data or None)."""
    await swd_drive(c, e, request or drv.swd_request(apndp, rnw, addr))
    if rnw:
        bits = await swd_sample(c, e, 38)       # turnaround, ACK, data, parity, turnaround
        ack = bits[1] | bits[2] << 1 | bits[3] << 2
        data = sum(b << i for i, b in enumerate(bits[4:36]))
        if ack == drv.SWD_ACK_OK:
            assert bits[36] == drv.swd_parity(data), "read parity"
        result = ack, data
    else:
        bits = await swd_sample(c, e, 5)        # turnaround, ACK, turnaround
        ack = bits[1] | bits[2] << 1 | bits[3] << 2
        if ack == drv.SWD_ACK_OK:
            await swd_drive(c, e, [(value >> i) & 1 for i in range(32)] + [drv.swd_parity(value)])
        result = ack, None
    await swd_drive(c, e, [0] * 8)              # idle cycles
    return result


@cocotb.test()
async def swd_read_idcode_and_power_up(dut):
    """SWD host on engine 1: line reset, DPIDR, CTRL/STAT power-up handshake, error recovery."""
    c = await chip_up(dut)
    c.bus.set_pull(2, 1)                    # SWDIO pull-up
    dpidr = 0x0BC1_2477
    tgt = SwdTarget(dut.clk, c.bus.level, c.bus.drive, swclk=3, swdio=2, dpidr=dpidr,
                    chip_drives=lambda: (c.bus.chip_out()[1] >> 2) & 1)
    cocotb.start_soon(tgt.run())
    await c.load(1, prog("swd"))
    await c.start([1])

    await swd_drive(c, 1, drv.swd_line_reset())
    assert await swd_transfer(c, 1, 0, 1, 0x0) == (drv.SWD_ACK_OK, dpidr)
    assert await swd_transfer(c, 1, 0, 0, 0x4, 0x5000_0000) == (drv.SWD_ACK_OK, None)
    assert await swd_transfer(c, 1, 0, 1, 0x4) == (drv.SWD_ACK_OK, 0xF000_0000), "power-up ACKs"
    assert tgt.errors == [], tgt.errors

    # a request with bad parity gets no answer (the pull-up reads as ACK 0b111) ...
    bad = drv.swd_request(0, 1, 0x0)
    bad[5] ^= 1
    ack, _ = await swd_transfer(c, 1, 0, 1, 0x0, request=bad)
    assert ack == 0b111, f"ACK {ack:03b} to a bad request"
    assert len(tgt.errors) == 1 and "bad request" in tgt.errors[0], tgt.errors
    # ... until a line reset
    await swd_drive(c, 1, drv.swd_line_reset())
    assert await swd_transfer(c, 1, 0, 1, 0x0) == (drv.SWD_ACK_OK, dpidr)
    assert tgt.line_resets == 2

    # phases that exactly fill their words: drive 32 idle cycles, sample 32 and 64
    await swd_drive(c, 1, [0] * 32)
    for cycles in (32, 64):
        assert await swd_sample(c, 1, cycles) == [1] * cycles, "released line reads as the pull-up"
        await swd_drive(c, 1, drv.swd_line_reset())
        assert await swd_transfer(c, 1, 0, 1, 0x0) == (drv.SWD_ACK_OK, dpidr), cycles


# -------------------------------------------------------------------- 1-Wire
async def onewire_case(dut, clkdiv: int, clk_per_us: float):
    c = await chip_up(dut)
    c.bus.set_pull(4, 1)
    await c.load(0, prog("onewire", CLKDIV=clkdiv))
    await c.start([0])

    async def reset() -> bool:
        await c.push(0, drv.ONEWIRE_RESET)
        return drv.onewire_presence(await c.pop(0))

    async def touch(b: int) -> int:
        await c.push(0, drv.onewire_touch(b))
        return drv.onewire_byte(await c.pop(0))

    assert not await reset(), "presence reported with no device on the bus"
    dev = OneWireDevice(dut.clk, c.bus.level, c.bus.drive, pin=4, clk_per_us=clk_per_us,
                        serial=bytes([0x9A, 0x3C, 0x51, 0x08, 0x00, 0x00]), temp_raw=0x0191)
    cocotb.start_soon(dev.run())

    assert await reset(), "no presence pulse"
    assert await touch(0x33) == 0x33                 # READ ROM (the line shows what we wrote)
    rom = bytes([await touch(0xFF) for _ in range(8)])
    assert rom == dev.rom, f"ROM {rom.hex()} state={dev.state} cmds={dev.commands} errs={dev.errors} pulses={sorted(set(dev.low_pulses))[:8]}"
    assert drv.onewire_crc8(rom) == 0, "ROM CRC"

    assert await reset()
    await touch(0xCC)                                # SKIP ROM
    await touch(0xBE)                                # READ SCRATCHPAD
    sp = bytes([await touch(0xFF) for _ in range(9)])
    assert drv.onewire_crc8(sp) == 0, f"scratchpad CRC {sp.hex()}"
    temp = int.from_bytes(sp[0:2], "little", signed=True) / 16
    assert temp == 25.0625, temp

    assert dev.resets == 2 and dev.commands == [0x33, 0xCC, 0xBE] and dev.errors == [], (dev.commands, dev.errors)
    short = [w for w in dev.low_pulses if w < 30]
    long_ = [w for w in dev.low_pulses if w >= 30]
    assert short and all(1 <= w < 15 for w in short), f"write-1/read pulses {sorted(set(short))} us"
    assert long_ and all(60 <= w <= 120 for w in long_), f"write-0 pulses {sorted(set(long_))} us"


@cocotb.test()
async def onewire_presence_rom_and_temperature(dut):
    """1-Wire master on engine 0: presence, READ ROM, SKIP ROM + READ SCRATCHPAD, slot timing."""
    await onewire_case(dut, 50, 50)


@cocotb.test()
async def onewire_at_33mhz(dut):
    """The same at the chip's 33.3 MHz clock, where a tick is 1.02 us (CLKDIV 34)."""
    await onewire_case(dut, 34, 100 / 3)


# ---------------------------------------------------------------------- PS/2
async def ps2_case(dut, clkdiv: int, clk_per_us: float):
    c = await chip_up(dut)
    for p in (5, 6):
        c.bus.set_pull(p, 1)
    kbd = Ps2Device(dut.clk, c.bus.drive, clk_pin=5, data_pin=6, clk_per_us=clk_per_us)
    await c.load(1, prog("ps2_rx", CLKDIV=clkdiv))
    await c.start([1])
    await ClockCycles(dut.clk, 1000)
    assert (await c.status(1)) >> 19 & 1, "engine should sleep while the bus is idle"

    async def send_all():
        await kbd.send(0x1C)                    # 'A' make
        await kbd.send(0xF0)                    # break prefix
        await kbd.send(0x1C)                    # 'A' break
        await kbd.send(0x5A, bad_parity=True)   # Enter, with a parity error
        await kbd.send(0x29, stop_after=5)      # Space, cut short after 5 bits
        await kbd.send(0x29)                    # Space again, complete
    t = cocotb.start_soon(send_all())
    got = [drv.ps2_frame(await c.pop(1, timeout_clks=10_000_000)) for _ in range(6)]
    await t
    assert got[:3] == [(0x1C, True), (0xF0, True), (0x1C, True)], got
    assert got[3] == (0x5A, False), f"parity error not flagged: {got[3]}"
    assert got[4][1] is False, f"cut-short frame not flagged: {got[4]}"
    assert got[5] == (0x29, True), f"no resync after the cut-short frame: {got[5]}"


@cocotb.test()
async def ps2_keyboard_frames_parity_and_resync(dut):
    """PS/2 receiver on engine 1: scancodes, a parity error, and a frame cut short."""
    await ps2_case(dut, 250, 50)


@cocotb.test()
async def ps2_at_33mhz(dut):
    """The same at the chip's 33.3 MHz clock (CLKDIV 167)."""
    await ps2_case(dut, 167, 100 / 3)


# ----------------------------------------------------------------------- CAN
async def can_case(dut, clkdiv: int, bit_clks: int):
    c = await chip_up(dut)
    bus = CanBus(dut.clk, c.bus.level, c.bus.drive, txd=10, rxd=17)
    rx = CanNode(bus, bit_clks=bit_clks)
    await c.load(2, prog("can", CLKDIV=clkdiv))  # TXD is dominant until the program sets it:
    await c.start([2])                       # load before joining the bus (transceiver enable)
    cocotb.start_soon(bus.run())
    cocotb.start_soon(rx.run())

    async def send(ident: int, data: bytes):
        chk, unchk = drv.can_frame(ident, data)
        for w in drv.can_words(chk, unchk):
            await c.push(2, w)
        rb, st = await c.pop(2), await c.pop(2)
        return drv.can_result(rb, st, len(chk), len(unchk)), chk

    (acked, lost), _ = await send(0x123, bytes([0xA5, 0x5A]))
    assert (acked, lost) == (True, None), (acked, lost)
    assert rx.received == [(0x123, bytes([0xA5, 0x5A]))], rx.received

    # another node starts a frame with a lower (higher-priority) ID in the same slot
    other = CanNode(bus, bit_clks=bit_clks)
    other.queue(0x120, bytes([0x01]))
    cocotb.start_soon(other.run())
    (acked, lost), chk = await send(0x123, bytes([0x11]))
    assert lost is not None and not acked, (acked, lost)
    assert chk[lost] == 1, "we can only lose on a recessive bit"
    await ClockCycles(dut.clk, 8000)
    assert other.sent and not other.lost_arbitration
    assert rx.received[-1] == (0x120, bytes([0x01])), rx.received

    # retry once the bus is idle
    (acked, lost), _ = await send(0x123, bytes([0x11]))
    assert (acked, lost) == (True, None), (acked, lost)
    assert rx.received[-1] == (0x123, bytes([0x11]))

    # nobody ACKs
    rx.ack = other.ack = False
    await ClockCycles(dut.clk, 2000)
    (acked, lost), _ = await send(0x7FF, bytes())
    assert (acked, lost) == (False, None), (acked, lost)
    assert rx.errors == [] and other.errors == [], (rx.errors, other.errors)

    # a frame of exactly 64 bits (two full FIFO words), then another frame: the
    # second header must not be taken for more bits of the first
    rx.ack = True
    await ClockCycles(dut.clk, 2000)
    chk, unchk = drv.can_frame(0x000, bytes([0x31, 0x32]))
    assert (len(chk) + len(unchk)) % 32 == 0
    for ident, data in ((0x000, bytes([0x31, 0x32])), (0x2AA, bytes([0x77]))):
        (acked, lost), _ = await send(ident, data)
        assert (acked, lost) == (True, None), (ident, acked, lost)
        assert rx.received[-1] == (ident, data), rx.received
        await ClockCycles(dut.clk, 2000)
    assert rx.errors == [], rx.errors


@cocotb.test()
async def can_ack_arbitration_and_retry(dut):
    """CAN on engine 2 at 500 kbit/s (50 MHz): an ACKed frame, lost arbitration, retry,
    no ACK, and a frame that exactly fills its FIFO words."""
    await can_case(dut, 10, 100)


@cocotb.test()
async def can_500k_from_a_30mhz_clock(dut):
    """The same with the dividers for a 30 MHz chip clock: CLKDIV 6, 60 clocks per bit.
    (33.3 MHz has no whole divider for the standard CAN rates.)"""
    await can_case(dut, 6, 60)


# --------------------------------------------------------- low-speed USB host
class UsbHost:
    """What the host processor does with usb_ls_host: control transfers and polling."""

    def __init__(self, c: Chip, e: int):
        self.c, self.e, self.addr = c, e, 0

    async def bus_reset(self, clks: int):
        """SE0: pause the engine (a running one would overwrite POE), then drive both lines low."""
        run = self.c.run_mask
        await self.c.stop([self.e])
        lut3 = await self.c.eread(self.e, isa.E_LUT + 3)
        await self.c.ewrite(self.e, isa.E_LUT + 3, 0)
        await self.c.ewrite(self.e, isa.E_POE, 0xC0)
        await ClockCycles(self.c.dut.clk, clks)
        await self.c.ewrite(self.e, isa.E_POE, 0)
        await self.c.ewrite(self.e, isa.E_LUT + 3, lut3)
        self.c.run_mask = run
        await self.c.host.write(isa.G_CTRL, run)      # go on where it was: no restart pulse

    async def transact(self, words: list[int]) -> tuple[int | None, bytes, bool]:
        """Queue one transaction and return the reply once the engine is idle again."""
        for w in words:                          # back to back: no polling needed (see the program)
            await self.c.ewrite(self.e, isa.E_TXFIFO, w)
        got = []
        for _ in range(200):
            st = await self.c.status(self.e)
            if not st & (1 << 12):
                got.append(await self.c.eread(self.e, isa.E_RXFIFO))
            elif st & (1 << 17) and st >> 24 == 0 and st & (1 << 4):
                return drv.usb_reply(got)
        raise AssertionError("the engine never became idle")

    async def setup(self, request: bytes) -> int | None:
        return (await self.transact(drv.usb_out_words(self.addr, 0, request, drv.USB_DATA0, setup=True)))[0]

    async def control_in(self, request: bytes) -> bytes:
        assert await self.setup(request) == drv.USB_ACK
        want, data, pid = request[6], b"", drv.USB_DATA1
        while len(data) < want:
            got, d, good = await self.transact(drv.usb_in_words(self.addr, 0))
            assert got == pid and good, (got, d, good)
            data += d
            pid ^= drv.USB_DATA0 ^ drv.USB_DATA1
            if len(d) < 8:
                break
        assert (await self.transact(drv.usb_out_words(self.addr, 0, b"", drv.USB_DATA1)))[0] == drv.USB_ACK
        return data

    async def control_none(self, request: bytes) -> None:
        assert await self.setup(request) == drv.USB_ACK
        assert await self.transact(drv.usb_in_words(self.addr, 0)) == (drv.USB_DATA1, b"", True)


async def usb_case(dut, ppm: float):
    c = await chip_up(dut)
    c.bus.set_pull(7, 1)                          # the keyboard's pull-up on D- (D+ is pulled down)
    kb = UsbKeyboard(dut.clk, c.bus.level, c.bus.drive, dp=6, dm=7, ppm=ppm)
    cocotb.start_soon(kb.run())
    await c.load(0, prog("usb_ls_host"))
    await c.start([0])
    h = UsbHost(c, 0)
    await h.bus_reset(400)
    assert kb.log == ["RESET"], kb.log
    # nobody at address 9: no reply, and the queued ACK must not be sent
    h.addr = 9
    assert await h.transact(drv.usb_in_words(9, 0)) == (None, b"", False)
    h.addr = 0
    # enumeration, as an operating system does it
    get_desc = bytes([0x80, 6, 0, 1, 0, 0])
    assert await h.control_in(get_desc + bytes([8, 0])) == DEVICE_DESC[:8]
    await h.control_none(bytes([0x00, 5, 0x55, 0, 0, 0, 0, 0]))
    h.addr = 0x55
    assert await h.control_in(get_desc + bytes([18, 0])) == DEVICE_DESC
    assert await h.setup(bytes([0x80, 6, 0, 0x22, 0, 0, 8, 0])) == drv.USB_STALL
    await h.control_none(bytes([0x00, 9, 1, 0, 0, 0, 0, 0]))
    assert kb.config == 1
    await c.ewrite(0, isa.E_TXFIFO, drv.USB_KEEPALIVE_WORD)
    # poll the keyboard: nothing (NAK, and no ACK from us), then reports, one ACK lost on the way.
    # The all-ones and all-zeros reports need the most and the fewest stuffed bits.
    assert await h.transact(drv.usb_in_words(0x55, 1)) == (drv.USB_NAK, b"", True)
    reports = [bytes([2, 0, 4, 0, 0, 0, 0, 0]), b"\xff" * 8, bytes(8)]
    kb.reports = list(reports)
    assert await h.transact(drv.usb_in_words(0x55, 1)) == (drv.USB_DATA0, reports[0], True)
    kb.drop_next_ack = True
    assert await h.transact(drv.usb_in_words(0x55, 1)) == (drv.USB_DATA1, reports[1], True)
    assert await h.transact(drv.usb_in_words(0x55, 1)) == (drv.USB_DATA1, reports[1], True), "resent: same toggle"
    assert await h.transact(drv.usb_in_words(0x55, 1)) == (drv.USB_DATA0, reports[2], True)
    assert kb.reports == []
    # a damaged packet is reported as bad
    kb.reports, kb.corrupt_next = [reports[0]], True
    pid, _, good = await h.transact(drv.usb_in_words(0x55, 1))
    assert pid == drv.USB_DATA1 and not good
    assert kb.errors == [], kb.errors[:5]


@cocotb.test()
async def usb_keyboard_enumerates(dut):
    await usb_case(dut, 0)


@cocotb.test()
async def usb_keyboard_with_a_fast_clock(dut):
    await usb_case(dut, -15000)                   # 1.5 %, the most the specification allows


@cocotb.test()
async def usb_keyboard_with_a_slow_clock(dut):
    await usb_case(dut, 15000)


# ------------------------------------------------------- all three engines
@cocotb.test()
async def three_engines_concurrently(dut):
    """UART TX on engine 0, SPI mode 0 on engine 1 and a JTAG IDCODE scan on
    engine 2, all started on the same clock and running at the same time."""
    c = await chip_up(dut)
    await c.load(0, prog("uart_tx", CLKDIV=25))
    await c.load(1, prog("spi_ctrl", CPOL=0, CPHA=0, CLKDIV=3))
    await c.load(2, prog("jtag"))
    c.bus.drive(16, 0)
    c.bus.set_pull(15, 1)
    dev = SpiDevice(dut.clk, c.bus.level, c.bus.drive, sck=9, cs=10, mosi=11, miso=16, mode=0)
    dev.reply = [0x11, 0x22, 0x33, 0x44]
    cocotb.start_soon(dev.run())
    idcode = 0x4BA0_0477
    tap = JtagTap(dut.clk, c.bus.level, c.bus.drive, tck=12, tms=13, tdi=14, tdo=15, idcode=idcode)
    cocotb.start_soon(tap.run())
    await c.host.write(isa.G_CTRL, 0b111 | 0b111 << 8)
    c.run_mask = 0b111
    uart_data = [0xDE, 0xAD, 0xBE, 0xEF]
    got = []

    async def rx():
        for _ in uart_data:
            got.append(await uart_receive(dut.clk, uo_bit(dut, 0), 50, timeout_clks=20000))
    t = cocotb.start_soon(rx())
    for b in uart_data:
        await c.ewrite(0, isa.E_TXFIFO, b)
    tms = [int(b) for b in "11111" + "0100" + "0" * 31 + "1" + "10"]
    for w in drv.jtag_words(tms, [0] * len(tms)):
        await c.push(2, w)
    for w in drv.spi_frame([0xCA, 0xFE, 0xBA, 0xBE]):
        await c.push(1, w)
    spi_rx = [drv.spi_rx_byte(await c.pop(1)) for _ in range(4)]
    words = [await c.pop(2) for _ in range(drv.jtag_result_words(len(tms)))]
    tdo = drv.jtag_tdo(words, len(tms))
    await t
    assert got == uart_data
    assert dev.frames == [[0xCA, 0xFE, 0xBA, 0xBE]] and spi_rx == [0x11, 0x22, 0x33, 0x44]
    assert sum(b << i for i, b in enumerate(tdo[9:41])) == idcode
