"""Random differential test: pe_engine RTL vs tools/pe_model.py, compared every clock.

Each case loads a random program and random configuration (clock divider,
windows, shift control, side-set, timeout, sleep, LUTs), then runs it with
random pin inputs, random event flags, random host FIFO traffic and instruction rewrites while running. After every
clock the architectural state (PC, X, Y, ISR, OSR, shift counts, delay, pins,
pin directions, timeout flag, sleep, FIFO levels) and the outputs (pins with
LUT override, event set/clear, RX FIFO read data) must match the model.

Env: DIFF_CASES (default 60), DIFF_CYCLES (default 300), DIFF_SEED.
"""

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

import pe_isa as isa
from pe_model import EngineModel

FIELDS = ["pc", "x", "y", "isr", "osr", "isr_cnt", "osr_cnt", "dly", "pout", "poe", "tmo_flag", "sleeping", "tmo_sticky"]


def rand_instr(rng: random.Random) -> int:
    op = rng.randrange(8)
    hi = rng.randrange(32)  # delay / side-set
    lo = rng.randrange(256)
    if op == 1:  # WAIT: keep pin indices in range most of the time
        src = rng.randrange(4)
        idx = rng.randrange(20) if src < 2 else rng.randrange(32)
        lo = (rng.randrange(2) << 7) | (src << 5) | idx
    return op << 13 | hi << 8 | lo


def rand_config(rng: random.Random) -> list[tuple[int, int]]:
    w = []
    w.append((isa.E_CLKDIV, rng.choice([0, 1, 1, 2, 3, 5])))
    wb, wt = sorted(rng.sample(range(32), 2)) if rng.random() < 0.5 else (0, 31)
    w.append((isa.E_EXECCTRL, isa.pack_execctrl(wb, wt, rng.randrange(32), rng.randrange(32), rng.randrange(2))))
    w.append((isa.E_SHIFTCTRL, isa.pack_shiftctrl(rng.randrange(2), rng.randrange(2), rng.randrange(2),
                                                   rng.randrange(2), rng.randrange(32), rng.randrange(32),
                                                   rng.randrange(4), rng.randrange(2))))
    w.append((isa.E_PINCTRL, isa.pack_pinctrl(rng.randrange(20), rng.randrange(64), rng.randrange(20),
                                               rng.randrange(8), rng.randrange(20), rng.randrange(20))))
    w.append((isa.E_PINMASK, rng.getrandbits(20)))
    w.append((isa.E_TIMEOUT, rng.choice([0, 0, 1, 2, 3, 7])))
    w.append((isa.E_X, rng.choice([0, 1, 2, 5, rng.getrandbits(32)])))
    w.append((isa.E_Y, rng.choice([0, 1, 3, rng.getrandbits(32)])))
    for k in range(8):
        sel = sum(rng.randrange(16) << (4 * j) for j in range(4))
        w.append((isa.E_LUT + k, sel << 16 | rng.getrandbits(16)))
        w.append((isa.E_LUTCTRL + k, isa.pack_lutctrl(rng.randrange(2), rng.randrange(2),
                                                       int(rng.random() < 0.3), rng.randrange(20))))
    return w


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = EngineModel()

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 20, unit="ns").start())
        d.rst_n.value = 0
        d.run.value = 0
        d.restart.value = 0
        d.we.value = 0
        d.re.value = 0
        d.addr.value = 0
        d.wdata.value = 0
        d.pins_in.value = 0
        d.ev_flags.value = 0
        for _ in range(3):
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1

    async def cycle(self, *, run=0, restart=0, pins=0, ev=0, write=None, pop=False):
        """Drive one clock (inputs set on the falling edge), step the model, compare."""
        d, m = self.dut, self.m
        d.run.value = run
        d.restart.value = restart
        d.pins_in.value = pins
        d.ev_flags.value = ev
        d.we.value = 1 if write else 0
        d.re.value = 1 if pop else 0
        if write:
            d.addr.value, d.wdata.value = write
            m.host_write(*write)
        elif pop:
            d.addr.value = isa.E_RXFIFO
        await Timer(1, unit="ns")
        # combinational outputs before the edge
        rtl_pins = int(d.pin_out.value)
        rtl_evs, rtl_evc = int(d.ev_set.value), int(d.ev_clr.value)
        rtl_rd = int(d.rdata.value) if pop else None
        pre = (m.pc, m.imem[m.pc], m.state(), m.cfg_div, m.divc, m.autopull, m.pull_th, m.out_right, m.txf.level, m.bubble)
        exp_pins = m.pin_out(pins)
        exp_rd = m.host_pop() if pop else None
        m.clock(pins_in=pins, ev_flags=ev, run=run, restart=restart)
        assert rtl_pins == exp_pins, f"pin_out rtl={rtl_pins:05x} model={exp_pins:05x}"
        assert (rtl_evs, rtl_evc) == (m.ev_set, m.ev_clr), f"events rtl={rtl_evs:02x}/{rtl_evc:02x} model={m.ev_set:02x}/{m.ev_clr:02x}"
        if pop:
            assert rtl_rd == exp_rd, f"rx pop rtl={rtl_rd:08x} model={exp_rd:08x}"
        await RisingEdge(d.clk)
        await ReadOnly()
        st = m.state()
        for f in FIELDS:
            rv = int(getattr(d, f).value)
            assert rv == st[f], f"{f}: rtl={rv:#x} model={st[f]:#x} pre(pc,ins,state,div,divc,autopull,pull_th,out_right,txlvl,bubble)={pre}"
        assert int(d.u_txf.level.value) == st["tx_level"], "tx fifo level"
        assert int(d.u_rxf.level.value) == st["rx_level"], "rx fifo level"
        await FallingEdge(d.clk)


@cocotb.test()
async def random_programs_match_model(dut):
    seed = int(os.environ.get("DIFF_SEED", "1"))
    cases = int(os.environ.get("DIFF_CASES", "60"))
    cycles = int(os.environ.get("DIFF_CYCLES", "300"))
    rng = random.Random(seed)
    b = Bench(dut)
    await b.start()
    total = 0
    for case in range(cases):
        b.m.__init__()  # fresh model; RTL is reset below
        dut.rst_n.value = 0
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        dut.rst_n.value = 1
        prog = [rand_instr(rng) for _ in range(32)]
        for a, w in enumerate(prog):
            await b.cycle(write=(isa.E_IMEM + a, w))
        for off, v in rand_config(rng):
            await b.cycle(write=(off, v))
        await b.cycle(restart=1)
        pins = rng.getrandbits(20)
        ev = 0
        toggle = rng.choice([0.02, 0.1, 0.4])
        for cyc in range(cycles):
            for _ in range(rng.choice([0, 0, 0, 1, 3])):
                if rng.random() < toggle:
                    pins ^= 1 << rng.randrange(20)
            if rng.random() < 0.05:
                ev ^= 1 << rng.randrange(8)
            r = rng.random()
            write = (isa.E_TXFIFO, rng.getrandbits(32)) if r < 0.05 else None
            if 0.1 <= r < 0.11:
                write = (isa.E_STATUS, 0)
            if 0.11 <= r < 0.13:   # rewrite an instruction while the program runs
                m = b.m           # aim at the words the fetch logic is about to read
                a = rng.choice([rng.randrange(32), m.pc, (m.pc + 1) & 31, m.imem[m.pc] & 31, m.start_pc])
                write = (isa.E_IMEM + a, rand_instr(rng))
            pop = 0.05 <= r < 0.1
            restart = 1 if rng.random() < 0.003 else 0
            run = 0 if rng.random() < 0.02 else 1
            try:
                await b.cycle(run=run, restart=restart, pins=pins, ev=ev, write=write, pop=pop)
            except AssertionError as e:
                raise AssertionError(f"case {case} (seed {seed}) cycle {cyc}: {e}; program={[hex(p) for p in prog]}") from None
            total += 1
    dut._log.info(f"{cases} random programs, {total} compared cycles, seed {seed}: all match")
