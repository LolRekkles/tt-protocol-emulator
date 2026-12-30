"""Power scenarios for the gate-level netlist (see power_flow.py).

Each scenario sets the chip up first, then raises pwr_tb.dump_go and runs a
fixed window with no host traffic, so the VCD holds only the measured activity.
POWER_SCENARIO selects the scenario; the window length (clocks) and the number
of protocol bytes moved in it are written to POWER_META.
"""
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles

import drivers as drv
import pe_isa as isa
from models import chip as chip_bench
from models.chip import Chip
from models.i2c_target import I2cTarget
from models.uart_model import uart_receive, uart_send
from pasm import assemble_file

PROG = Path(__file__).resolve().parents[2] / "programs"
UART_DIV = 145                       # 115200 baud at 33.3 MHz (2 ticks per bit)
chip_bench.CLK_NS = int(os.environ["POWER_CLK_NS"])
CLKS_PER_BYTE = 10 * 2 * UART_DIV    # 8N1 frame


def prog(name, **d):
    return assemble_file(PROG / f"{name}.pasm", d)


async def window(dut, clks: int, nbytes: int):
    dut.dump_go.value = 1
    await ClockCycles(dut.clk, clks)
    Path(os.environ["POWER_META"]).write_text(json.dumps({"clks": clks, "bytes": nbytes}))


@cocotb.test()
async def scenario(dut):
    name = os.environ["POWER_SCENARIO"]
    c = Chip(dut)
    await c.reset()
    c.bus.drive(15, 1)                       # UART RX line idle high
    await ClockCycles(dut.clk, 200)

    if name == "idle":                       # nothing loaded, nothing running
        await window(dut, 3 * CLKS_PER_BYTE, 0)

    elif name == "uart_tx":                  # engine 0 streams bytes, host idle
        await c.load(0, prog("uart_tx", CLKDIV=UART_DIV))
        await c.start([0])
        data = [0x55, 0xA5, 0x3C, 0xC3, 0x0F]
        got = []

        async def rx():
            for _ in data:
                got.append(await uart_receive(dut.clk, lambda: (int(dut.uo_out.value) >> 0) & 1,
                                              2 * UART_DIV, timeout_clks=40 * UART_DIV))
        t = cocotb.start_soon(rx())
        for b in data:                       # 1 byte in OSR + 4 in the FIFO
            await c.ewrite(0, 0x2B, drv.uart_tx_word(b))
        await ClockCycles(dut.clk, CLKS_PER_BYTE // 2)   # host done; mid-way through byte 1
        await window(dut, 3 * CLKS_PER_BYTE, 3)
        await t
        assert got == data, got

    elif name == "uart_rx_idle":             # receiver armed, line idle (engine asleep if gated build)
        await c.load(1, prog("uart_rx", CLKDIV=UART_DIV // 4))
        await c.start([1])
        await ClockCycles(dut.clk, 200)
        await window(dut, 3 * CLKS_PER_BYTE, 0)

    elif name == "uart_rx":                  # receiver takes 3 back-to-back bytes, host idle
        await c.load(1, prog("uart_rx", CLKDIV=UART_DIV // 4))
        await c.start([1])
        await ClockCycles(dut.clk, 200)
        data = [0x5A, 0x81, 0xE7]
        cpb = 8 * (UART_DIV // 4)

        async def tx():
            for b in data:
                await uart_send(dut.clk, lambda v: c.bus.drive(15, v), cpb, b)
        t = cocotb.start_soon(tx())
        await window(dut, 3 * 10 * cpb, 3)
        await t
        await ClockCycles(dut.clk, cpb)
        got = [drv.uart_rx_byte(await c.pop(1)) for _ in data]
        assert got == data, got

    elif name == "three":                    # I2C, UART and WS2812 at the same time, one per engine
        c.bus.set_pull(0, 1)
        c.bus.set_pull(1, 1)
        await c.load(0, prog("i2c_ctrl", CLKDIV=17, D=9))
        await c.load(1, prog("uart_tx", CLKDIV=UART_DIV))
        await c.load(2, prog("ws2812", CLKDIV=4))
        ns = chip_bench.CLK_NS
        dev = I2cTarget(dut.clk, c.bus.level, c.bus.drive, sda=0, scl=1, addr=0x50,
                        t_low_min=4700 // ns, t_high_min=4000 // ns)
        cocotb.start_soon(dev.run())
        text, leds = [0x32, 0x33, 0x2E, 0x35], [(0, 103, 255), (0, 163, 90), (255, 208, 0), (255, 45, 0)]
        got, highs = [], []

        async def serial():
            for _ in text:
                got.append(await uart_receive(dut.clk, lambda: int(dut.uo_out.value) & 1,
                                              2 * UART_DIV, timeout_clks=40 * UART_DIV))

        async def lights():
            line = lambda: int(dut.uo_out.value) >> 4 & 1  # noqa: E731
            while len(highs) < 24 * len(leds):
                while not line():
                    await ClockCycles(dut.clk, 1)
                n = 0
                while line():
                    n += 1
                    await ClockCycles(dut.clk, 1)
                highs.append(n * ns)
        # Fill the FIFOs while the engines are paused, so the host is silent while they work
        # (start, then pause: a restart empties the FIFOs).
        await c.start([0, 1, 2])
        await c.stop([0, 1, 2])
        for e, words in enumerate([[drv.I2C_START, drv.i2c_write(0xA0), drv.i2c_write(0x10), drv.i2c_write(0x42)],
                                   [drv.uart_tx_word(b) for b in text], [drv.ws2812_word(*led) for led in leds]]):
            for w in words:
                await c.ewrite(e, 0x2B, w)
        ran = [cocotb.start_soon(serial()), cocotb.start_soon(lights())]
        await c.host.write(isa.G_CTRL, 0b111)
        await window(dut, 3700, 0)           # the shortest job, four lights, takes 3840 clocks
        assert len(highs) >= 90 and len(got) == 1 and "P" not in dev.log, "an engine was idle in the window"
        for t in ran:
            await t
        assert got == text, got
        bits = [int(b) for r, g, bl in leds for b in f"{g << 16 | r << 8 | bl:024b}"]
        assert [int(h > 600) for h in highs] == bits
        acks = [drv.i2c_result(await c.pop(0)) for _ in range(3)]
        assert acks == [(0xA0, True), (0x10, True), (0x42, True)] and dev.mem[0x10] == 0x42 and dev.errors == []

    else:
        raise ValueError(name)
