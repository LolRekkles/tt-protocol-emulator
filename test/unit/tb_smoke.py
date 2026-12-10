# Cocotb tests for smoke_dff (checks the unit-test runner itself).
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly


@cocotb.test()
async def smoke_resets_and_captures(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.d.value = 1
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    await ReadOnly()
    assert dut.q.value == 0, "q must be 0 while in reset"
    await ClockCycles(dut.clk, 1)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)
    await ReadOnly()
    assert dut.q.value == 1, "q must capture d after reset"
