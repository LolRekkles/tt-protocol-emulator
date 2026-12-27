# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0
"""Top-level tests run by the Tiny Tapeout CI on the RTL and on the gate-level netlist.

The chip is driven only through its pins: the 4-wire SPI host link loads the
example programs, and bus models check the protocol pins. The full suite (19
tests, plus a random differential test of the engine against a Python model)
is in test/unit; this file runs a quick subset that also fits a gate-level sim.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "unit"), str(HERE.parent / "tools")]

import cocotb  # noqa: E402

import pe_isa as isa  # noqa: E402
import tb_chip  # noqa: E402  (helpers only; its own tests are not collected here)
from models.chip import Chip  # noqa: E402


async def chip_up(dut) -> Chip:
    c = Chip(dut)
    await c.reset()
    return c


@cocotb.test()
async def test_host_link(dut):
    """Chip ID, capabilities and a scratch register round trip over the SPI host link."""
    c = await chip_up(dut)
    assert await c.host.read(isa.G_ID) == 0x50450001
    caps = await c.host.read(isa.G_CAPS)
    assert caps & 0xF == 3, f"expected 3 engines, CAPS={caps:#x}"
    for v in (0xDEADBEEF, 0x12345678):
        await c.host.write(isa.G_SCRATCH, v)
        assert await c.host.read(isa.G_SCRATCH) == v


@cocotb.test()
async def test_uart_tx(dut):
    """Engine 0 runs the UART transmitter at 1 Mbaud; a UART model checks the bytes on uo[0]."""
    c = await chip_up(dut)
    await tb_chip.uart_tx_case(dut, c, 25, [0x55, 0xA5, 0x0F])


@cocotb.test()
async def test_spi_controller(dut):
    """Engine 0 runs the SPI controller (mode 0) against an SPI device model."""
    c = await chip_up(dut)
    await tb_chip.spi_case(dut, c, 0, 3, [[0x9F, 0x00]])


@cocotb.test()
async def test_uart_rx(dut):
    """Engine 1 runs the sleeping UART receiver; a UART model sends bytes on ui[3]."""
    c = await chip_up(dut)
    await tb_chip.uart_rx_case(dut, c, "uart_rx", 7, [0x3C, 0xC3])
