"""Cocotb tests for uart_tx (warm-up UART transmitter, 8N1).

Spec: docs/learn/02-uart.md. A transfer happens on a rising edge where
valid && ready. The start bit begins right after that edge; each bit lasts
exactly CLKS_PER_BIT clocks; ready stays 0 until the stop bit has finished.

All signals are sampled on rising clock edges (values just before the edge),
which is what the DUT itself sees.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge

from models.uart_model import uart_receive

CLK_NS = 20  # 50 MHz


def cpb(dut) -> int:
    return int(dut.CLKS_PER_BIT.value)


def tx(dut) -> int:
    return int(dut.tx.value)


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.valid.value = 0
    dut.data.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)


async def send(dut, byte: int, release_valid: bool = True) -> int:
    """Present `byte` with valid=1 until a handshake edge (valid && ready). Returns nothing useful."""
    dut.data.value = byte
    dut.valid.value = 1
    while True:
        await RisingEdge(dut.clk)
        if int(dut.ready.value) == 1:  # ready as seen by the DUT at this edge → handshake
            break
    if release_valid:
        dut.valid.value = 0


@cocotb.test()
async def idle_high_after_reset(dut):
    await reset(dut)
    await ReadOnly()
    assert dut.tx.value == 1, "tx must idle high after reset"
    assert dut.ready.value == 1, "ready must be 1 when idle"


@cocotb.test()
async def sends_bytes(dut):
    await reset(dut)
    n = cpb(dut)
    for byte in [0x55, 0xA5, 0x00, 0xFF, 0x80, 0x01]:
        rx = cocotb.start_soon(uart_receive(dut.clk, lambda: tx(dut), n, timeout_clks=20 * n))
        await send(dut, byte)
        got = await rx
        assert got == byte, f"sent 0x{byte:02X}, receiver got 0x{got:02X}"
        await ClockCycles(dut.clk, 2 * n)  # let the line idle between bytes


@cocotb.test()
async def bit_timing_exact(dut):
    """0x55 toggles the line at every bit boundary: start↓ b0↑ b1↓ ... b7↓ stop↑ = 10 edges, 9 gaps."""
    await reset(dut)
    n = cpb(dut)
    await send(dut, 0x55)
    edges = []
    prev, clk_idx = tx(dut), 0
    while len(edges) < 10 and clk_idx < 15 * n:
        await RisingEdge(dut.clk)
        clk_idx += 1
        cur = tx(dut)
        if cur != prev:
            edges.append(clk_idx)
        prev = cur
    assert len(edges) == 10, f"expected 10 line edges for 0x55, saw {len(edges)}"
    gaps = [b - a for a, b in zip(edges, edges[1:])]
    assert all(g == n for g in gaps), f"every bit must last exactly {n} clocks, got gaps {gaps}"


@cocotb.test()
async def busy_ignores_valid(dut):
    await reset(dut)
    n = cpb(dut)
    received = []

    async def collect():
        received.append(await uart_receive(dut.clk, lambda: tx(dut), n, timeout_clks=20 * n))

    rx = cocotb.start_soon(collect())
    await send(dut, 0x3C)  # handshake at this edge (index 0)

    ready_samples, tx_samples = [], []
    for i in range(1, 10 * n + 4):
        if i == 3 * n:  # mid-frame: offer a second byte for one clock
            dut.data.value = 0xC3
            dut.valid.value = 1
        if i == 3 * n + 1:
            dut.valid.value = 0
        await RisingEdge(dut.clk)
        ready_samples.append(int(dut.ready.value))
        tx_samples.append(tx(dut))
    await rx

    start = tx_samples.index(0)  # first sample of the start bit (sample i is at list index i-1)
    stop_end = start + 10 * n    # list index where the stop bit has finished
    assert start <= 1, f"start bit must begin right after the handshake, began {start + 1} clocks later"
    assert all(r == 0 for r in ready_samples[: stop_end - 1]), "ready must stay 0 until the stop bit has finished"
    assert 1 in ready_samples[stop_end - 1 : stop_end + 2], "ready must return to 1 when the stop bit finishes"

    # The 0xC3 offered mid-frame must have been ignored: no second frame starts.
    tail = []
    for _ in range(12 * n):
        await RisingEdge(dut.clk)
        tail.append(tx(dut))
    assert all(t == 1 for t in tail), "a byte offered while busy must be ignored (line must stay idle)"
    assert received == [0x3C], f"expected only 0x3C, got {[hex(b) for b in received]}"


@cocotb.test()
async def back_to_back(dut):
    await reset(dut)
    n = cpb(dut)
    data = [0x12, 0x34, 0x56]
    received, starts = [], []

    async def collect():
        for _ in data:
            received.append(await uart_receive(dut.clk, lambda: tx(dut), n, timeout_clks=20 * n))

    async def watch_starts():
        """Record the clock index of each start bit (skipping 1→0 edges inside a frame's data bits)."""
        prev, idx = tx(dut), 0
        while len(starts) < len(data):
            await RisingEdge(dut.clk)
            idx += 1
            cur = tx(dut)
            if prev == 1 and cur == 0:
                starts.append(idx)
                await ClockCycles(dut.clk, 10 * n - 1)  # jump to the last clock of this frame's stop bit
                idx += 10 * n - 1
                cur = tx(dut)
            prev = cur

    rx = cocotb.start_soon(collect())
    watcher = cocotb.start_soon(watch_starts())
    for i, byte in enumerate(data):
        await send(dut, byte, release_valid=(i == len(data) - 1))  # keep valid high between bytes
    await rx
    await watcher

    assert received == data, f"expected {[hex(b) for b in data]}, got {[hex(b) for b in received]}"
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(10 * n <= g <= 10 * n + 2 for g in gaps), (
        f"frames must follow each other with at most 2 idle clocks; start-to-start gaps {gaps}, frame = {10 * n}"
    )


@cocotb.test()
async def reset_mid_frame(dut):
    await reset(dut)
    n = cpb(dut)
    await send(dut, 0x00)  # all-zero byte keeps the line low through the data bits
    await ClockCycles(dut.clk, 4 * n)  # now in the middle of bit 3
    assert tx(dut) == 0, "test setup: line should be low mid-frame for 0x00"

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)  # first clock edge with rst_n low
    await ReadOnly()
    assert dut.tx.value == 1, "tx must go high on the first clock edge with rst_n low"

    await ClockCycles(dut.clk, 2)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)
    await ReadOnly()
    assert dut.ready.value == 1, "ready must be 1 after reset is released"
    assert dut.tx.value == 1, "tx must idle high after reset"
