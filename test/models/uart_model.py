"""Independent UART (8N1) receiver model, written from the UART spec, not from our RTL.

The line is read through a function (`get_line`) so the same model works on a
module's own `tx` port and on one bit of the top level's `uo_out` bus.
"""

from typing import Callable

from cocotb.triggers import ClockCycles, RisingEdge


async def uart_receive(
    clk,
    get_line: Callable[[], int],
    clks_per_bit: int,
    timeout_clks: int = 100_000,
) -> int:
    """Wait for one 8N1 frame on the line and return its byte.

    Samples on rising edges of `clk`: finds the 1→0 start edge, checks the
    start bit at its middle, samples each data bit at its middle (LSB first),
    and checks the stop bit. Raises AssertionError("framing") on a bad stop bit
    and TimeoutError if no frame starts within `timeout_clks` clocks.
    """
    prev = get_line()
    waited = 0
    while True:
        await RisingEdge(clk)
        cur = get_line()
        if prev == 1 and cur == 0:
            break
        prev = cur
        waited += 1
        if waited > timeout_clks:
            raise TimeoutError(f"no UART start bit within {timeout_clks} clocks")

    await ClockCycles(clk, clks_per_bit // 2)
    assert get_line() == 0, "start bit glitch: line high at middle of start bit"

    value = 0
    for bit in range(8):
        await ClockCycles(clk, clks_per_bit)
        value |= get_line() << bit

    await ClockCycles(clk, clks_per_bit)
    if get_line() != 1:
        raise AssertionError("framing")
    return value


async def uart_send(clk, set_line: Callable[[int], None], clks_per_bit: int, byte: int,
                    stop_bits: int = 1, bad_stop: bool = False) -> None:
    """Drive one 8N1 frame (LSB first). `bad_stop` sends a 0 stop bit (framing error)."""
    bits = [0] + [(byte >> i) & 1 for i in range(8)] + [0 if bad_stop else 1] * stop_bits
    for b in bits:
        set_line(b)
        await ClockCycles(clk, clks_per_bit)
    set_line(1)
