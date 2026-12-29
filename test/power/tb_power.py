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
from models.chip import Chip
from models.uart_model import uart_receive, uart_send
from pasm import assemble_file

PROG = Path(__file__).resolve().parents[2] / "programs"
UART_DIV = 217                       # 115200 baud at 50 MHz (2 ticks per bit)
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

    else:
        raise ValueError(name)
