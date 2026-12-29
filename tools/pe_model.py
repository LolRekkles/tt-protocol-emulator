"""Cycle-accurate reference model of one Protocol Emulator engine (pe_engine.v).

Written from docs/isa.md. The model advances one *system clock* per `clock()`
call, so random differential tests can compare it with the RTL every cycle.

    m = EngineModel()
    m.host_write(isa.E_IMEM + 0, word)  # queue a host write for the next clock
    m.clock(pins_in=0, ev_flags=0, run=1)
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pe_isa as isa  # noqa: E402

M32 = 0xFFFF_FFFF
M20 = (1 << 20) - 1


def rotl20(v: int, b: int) -> int:
    t = (((v & M20) << 20 | (v & M20)) << b) & ((1 << 40) - 1)
    return (t >> 20) & M20


def rotr20(v: int, b: int) -> int:
    t = ((v & M20) << 20 | (v & M20)) >> b
    return t & M20


def lomask(n: int) -> int:
    return M32 if n >= 32 else (1 << n) - 1


def win_write(cur: int, d: int, base: int, n: int) -> int:
    m = rotl20(lomask(n) & M20, base)
    return (cur & ~m & M20) | (rotl20(d, base) & m)


def rev32(v: int) -> int:
    return int(f"{v & M32:032b}"[::-1], 2)


@dataclass
class Fifo:
    data: list[int] = field(default_factory=list)

    @property
    def level(self) -> int:
        return len(self.data)

    @property
    def full(self) -> bool:
        return len(self.data) == isa.FIFO_DEPTH

    @property
    def empty(self) -> bool:
        return not self.data

    @property
    def head(self) -> int:
        return self.data[0] if self.data else 0


class EngineModel:
    def __init__(self) -> None:
        self.imem = [0] * isa.IMEM_DEPTH
        # config (reset values)
        self.cfg_div = 1
        self.wrap_bot, self.wrap_top, self.start_pc, self.jmp_src, self.sleep_en = 0, 31, 0, 0, 0
        self.in_right = self.out_right = self.autopush = self.autopull = 0
        self.push_th = self.pull_th = 0
        self.side_cnt = self.side_pindir = 0
        self.out_base = self.out_cnt = self.set_base = self.set_cnt = self.side_base = self.in_base = 0
        self.mask = 0
        self.tmo_limit = 0
        # LUT config
        self.tt = [0] * 8
        self.sel = [0] * 8
        self.c_reg = [0] * 8
        self.c_tick = [0] * 8
        self.c_pen = [0] * 8
        self.c_pin = [0] * 8
        self.q = [0] * 8
        # state
        self.pc = 0
        # one-clock fetch bubble after a computed jump (OUT PC / MOV PC): the
        # fetch register reloads from the new PC and nothing executes that clock
        self.bubble = 0
        self.x = self.y = self.isr = self.osr = 0
        self.isr_cnt, self.osr_cnt = 0, 32
        self.dly = self.divc = self.tmoc = 0
        self.tmo_flag = self.evt_wait = self.sleeping = self.stalled = 0
        self.tmo_sticky = 0
        self.pout = self.poe = 0
        self.txf, self.rxf = Fifo(), Fifo()
        # outputs of the last clock
        self.ev_set = self.ev_clr = 0
        self._writes: list[tuple[int, int]] = []
        self._pop = False

    # ------------------------------------------------------------ host side
    def host_write(self, off: int, val: int) -> None:
        self._writes.append((off, val & M32))

    def host_pop(self) -> int:
        """Pop RX FIFO on the next clock; returns the value that will be popped."""
        self._pop = True
        return self.rxf.head if not self.rxf.empty else 0

    # ------------------------------------------------------------- helpers
    def _in_win(self, pins: int) -> int:
        return rotr20(pins, self.in_base)

    def _lut_f(self, pins: int) -> list[int]:
        iw = self._in_win(pins)
        ext = (iw & 0x3F) | (rotr20(self.pout, self.out_base) & 1) << 6 | (rotr20(self.pout, self.side_base) & 1) << 7
        src = ext | sum(b << (8 + i) for i, b in enumerate(self.q))
        f = []
        for k in range(8):
            idx = 0
            for j in range(4):
                s = (self.sel[k] >> (4 * j)) & 15
                idx |= ((src >> s) & 1) << j
            f.append((self.tt[k] >> idx) & 1)
        return f

    def lut_out(self, pins: int) -> int:
        f = self._lut_f(pins)
        return sum(((self.q[k] if self.c_reg[k] else f[k]) << k) for k in range(8))

    def pin_out(self, pins: int) -> int:
        out = self.lut_out(pins)
        v = self.pout
        for p in range(20):
            for j in range(8):
                if self.c_pen[j] and self.c_pin[j] == p:
                    v = (v & ~(1 << p)) | (((out >> j) & 1) << p)
        return v

    def status(self) -> int:
        t, r = self.txf, self.rxf
        return (t.level | int(t.full) << 3 | int(t.empty) << 4 | r.level << 8 | int(r.full) << 11
                | int(r.empty) << 12 | self._run << 16 | self.stalled << 17 | self.tmo_flag << 18
                | self.sleeping << 19 | self.tmo_sticky << 20 | self.pc << 24)

    # ------------------------------------------------------------- one clock
    def clock(self, pins_in: int = 0, ev_flags: int = 0, run: int = 1, restart: int = 0) -> None:
        self._run = run
        pins_in &= M20
        sc = 2 if self.side_cnt == 3 else self.side_cnt
        lut = self.lut_out(pins_in)
        lut_f = self._lut_f(pins_in)
        tick = bool(run and not self.sleeping and (self.cfg_div <= 1 or self.divc == self.cfg_div - 1))

        ins = self.imem[self.pc]
        op, ds = ins >> 13, (ins >> 8) & 31
        if sc == 1:
            side_v, delay_v = ds >> 4, ds & 15
        elif sc == 2:
            side_v, delay_v = ds >> 3, ds & 7
        else:
            side_v, delay_v = 0, ds
        nbits = (ins & 31) or 32
        push_thr = self.push_th or 32
        pull_thr = self.pull_th or 32
        in_win = self._in_win(pins_in)

        # WAIT condition
        wsrc = (ins >> 5) & 3
        widx = ins & 31
        if wsrc == 0:
            wv = (pins_in >> widx) & 1 if widx < 20 else 0
        elif wsrc == 1:
            wv = (in_win >> widx) & 1 if widx < 20 else 0
        elif wsrc == 2:
            wv = (ev_flags >> (widx & 7)) & 1
        else:
            wv = (lut >> (widx & 7)) & 1
        wait_ok = wv == ((ins >> 7) & 1)

        # --- execute (combinational) ---
        stall = False
        computed = False
        pc_adv = self.wrap_bot if self.pc == self.wrap_top else (self.pc + 1) & 31
        pc_n, x_n, y_n, isr_n, osr_n = pc_adv, self.x, self.y, self.isr, self.osr
        isr_cnt_n, osr_cnt_n = self.isr_cnt, self.osr_cnt
        pout_n, poe_n = self.pout, self.poe
        tmoc_n, tmo_flag_n, evt_wait_n, sleep_n = self.tmoc, self.tmo_flag, self.evt_wait, 0
        tmo_wr, tmo_wr_v = False, self.tmo_limit
        tx_pop = rx_push = False
        rx_din = self.isr
        evs = evc = 0

        def src_val(s: int, for_mov: bool) -> int:
            return {0: in_win, 1: self.x, 2: self.y, 3: 0, 4: lut,
                    5: self.status() if for_mov else ev_flags, 6: self.isr, 7: self.osr}[s]

        if op == 0:  # JMP
            c = (ins >> 5) & 7
            if c == 0:
                j = True
            elif c == 1:
                j = self.x == 0
            elif c == 2:
                j, x_n = self.x != 0, (self.x - 1) & M32
            elif c == 3:
                j = self.y == 0
            elif c == 4:
                j, y_n = self.y != 0, (self.y - 1) & M32
            elif c == 5:
                jv = pins_in | lut << 20 | (ev_flags & 15) << 28
                j = bool((jv >> self.jmp_src) & 1)
            elif c == 6:
                j = self.osr_cnt < pull_thr
            else:
                j = bool(self.tmo_flag)
            if j:
                pc_n = ins & 31
        elif op == 1:  # WAIT
            if wait_ok:
                tmo_flag_n, tmoc_n = 0, 0
                if wsrc == 2 and (ins >> 4) & 1:
                    evc |= 1 << (ins & 7)
            elif self.tmo_limit != 0 and self.tmoc == self.tmo_limit - 1:
                tmo_flag_n, tmoc_n = 1, 0
            else:
                stall = True
                tmoc_n = (self.tmoc + 1) & 0xFFFF
                sleep_n = int(bool(self.sleep_en and self.tmo_limit == 0))
        elif op == 2:  # IN
            sv = src_val((ins >> 5) & 7, False)
            if self.in_right:
                shf = sv if nbits == 32 else ((self.isr >> nbits) | (sv << (32 - nbits))) & M32
            else:
                shf = ((self.isr << nbits) | (sv & lomask(nbits))) & M32
            csum = min(self.isr_cnt + nbits, 32)
            if self.autopush and csum >= push_thr:
                if self.rxf.full:
                    stall = True
                else:
                    rx_push, rx_din, isr_n, isr_cnt_n = True, shf, 0, 0
            else:
                isr_n, isr_cnt_n = shf, csum
        elif op == 3:  # OUT
            refill = bool(self.autopull and self.osr_cnt >= pull_thr)
            osrc = self.txf.head if refill else self.osr
            ocnt = 0 if refill else self.osr_cnt
            if refill and self.txf.empty:
                stall = True
            else:
                tx_pop = refill
                if self.out_right:
                    od = osrc & lomask(nbits)
                    osr_n = 0 if nbits == 32 else osrc >> nbits
                else:
                    od = osrc >> (32 - nbits)
                    osr_n = (osrc << nbits) & M32
                osr_cnt_n = min(ocnt + nbits, 32)
                d = (ins >> 5) & 7
                if d == 0:
                    pout_n = win_write(self.pout, od, self.out_base, min(nbits, self.out_cnt))
                elif d == 1:
                    x_n = od
                elif d == 2:
                    y_n = od
                elif d == 4:
                    poe_n = win_write(self.poe, od, self.out_base, min(nbits, self.out_cnt))
                elif d == 5:
                    pc_n = od & 31
                    computed = True
                elif d == 6:
                    isr_n, isr_cnt_n = od, nbits
        elif op == 4:  # PUSH / PULL
            cond, block = (ins >> 6) & 1, (ins >> 5) & 1
            if not (ins >> 7) & 1:
                if cond and self.isr_cnt < push_thr:
                    pass
                elif self.rxf.full:
                    if block:
                        stall = True
                    else:
                        isr_n, isr_cnt_n = 0, 0
                else:
                    rx_push, rx_din, isr_n, isr_cnt_n = True, self.isr, 0, 0
            else:
                if cond and self.osr_cnt < pull_thr:
                    pass
                elif self.txf.empty:
                    if block:
                        stall = True
                    else:
                        osr_n, osr_cnt_n = self.x, 0
                else:
                    tx_pop, osr_n, osr_cnt_n = True, self.txf.head, 0
        elif op == 5:  # MOV
            sv = src_val(ins & 7, True)
            mo = (ins >> 3) & 3
            mv = [sv, ~sv & M32, rev32(sv), (sv + 1) & M32][mo]
            d = (ins >> 5) & 7
            if d == 0:
                pout_n = win_write(self.pout, mv, self.out_base, self.out_cnt)
            elif d == 1:
                x_n = mv
            elif d == 2:
                y_n = mv
            elif d == 3:
                poe_n = win_write(self.poe, mv, self.out_base, self.out_cnt)
            elif d == 4:
                tmo_wr, tmo_wr_v = True, mv & 0xFFFF
            elif d == 5:
                pc_n = mv & 31
                computed = True
            elif d == 6:
                isr_n, isr_cnt_n = mv, 0
            else:
                osr_n, osr_cnt_n = mv, 0
        elif op == 6:  # EVT
            eo, ei = (ins >> 6) & 3, ins & 7
            if eo == 0:
                evs |= 1 << ei
            elif eo == 1:
                evc |= 1 << ei
            elif eo == 2:
                if not self.evt_wait:
                    evs |= 1 << ei
                    evt_wait_n, stall = 1, True
                elif (ev_flags >> ei) & 1:
                    stall = True
                else:
                    evt_wait_n = 0
            else:
                if (ev_flags >> ei) & 1:
                    evc |= 1 << ei
                else:
                    stall = True
        else:  # SET
            d, v = (ins >> 5) & 7, ins & 31
            if d == 0:
                pout_n = win_write(self.pout, v, self.set_base, self.set_cnt)
            elif d == 1:
                x_n = v
            elif d == 2:
                y_n = v
            elif d == 4:
                poe_n = win_write(self.poe, v, self.set_base, self.set_cnt)

        if sc:
            if self.side_pindir:
                poe_n = win_write(self.poe if stall else poe_n, side_v, self.side_base, sc)
            else:
                pout_n = win_write(self.pout if stall else pout_n, side_v, self.side_base, sc)
        if stall:
            pc_n, x_n, y_n, isr_n, osr_n = self.pc, self.x, self.y, self.isr, self.osr
            isr_cnt_n, osr_cnt_n = self.isr_cnt, self.osr_cnt
            tx_pop = rx_push = tmo_wr = False
            if self.side_pindir or sc == 0:
                pout_n = self.pout
            if not self.side_pindir or sc == 0:
                poe_n = self.poe

        wake = bool(self.sleeping and op == 1 and wait_ok)
        exec_ = ((tick and self.dly == 0) or wake) and not self.bubble
        self.ev_set = evs if exec_ else 0
        self.ev_clr = evc if exec_ else 0

        # --- clock edge ---
        host_push = [v for o, v in self._writes if o == isa.E_TXFIFO]
        host_pop = self._pop
        writes, self._writes, self._pop = self._writes, [], False

        # FIFOs (restart clears; else push/pop with current flags)
        if restart:
            self.txf.data.clear()
            self.rxf.data.clear()
        else:
            txp = bool(host_push) and not self.txf.full
            txo = (exec_ and tx_pop) and not self.txf.empty
            rxp = (exec_ and rx_push) and not self.rxf.full
            rxo = host_pop and not self.rxf.empty
            if txo:
                self.txf.data.pop(0)
            if txp:
                self.txf.data.append(host_push[-1])
            if rxo:
                self.rxf.data.pop(0)
            if rxp:
                self.rxf.data.append(rx_din)

        # LUT q
        for k in range(8):
            if restart:
                self.q[k] = 0
            elif not self.c_tick[k] or tick:
                self.q[k] = lut_f[k]

        divc_n = 0 if (not run or restart or self.sleeping or tick) else (self.divc + 1) & 0xFFFF

        # host writes
        for off, v in writes:
            self._apply_host_write(off, v)

        bubble_n = int(bool(exec_ and computed and not stall and not restart and not self.bubble))
        if restart:
            self.pc, self.x, self.y, self.isr, self.osr = self.start_pc, 0, 0, 0, 0
            self.isr_cnt, self.osr_cnt, self.dly, self.tmoc = 0, 32, 0, 0
            self.tmo_flag = self.evt_wait = self.sleeping = self.stalled = 0
            self.tmo_sticky = 0
        elif exec_:
            self.pc, self.x, self.y, self.isr, self.osr = pc_n, x_n, y_n, isr_n, osr_n
            self.isr_cnt, self.osr_cnt = isr_cnt_n, osr_cnt_n
            self.pout, self.poe = pout_n, poe_n
            self.tmoc, self.tmo_flag, self.evt_wait = tmoc_n, tmo_flag_n, evt_wait_n
            if op == 1 and tmo_flag_n and not stall:
                self.tmo_sticky = 1
            self.stalled, self.sleeping = int(stall), sleep_n
            self.dly = 0 if stall else delay_v
            if tmo_wr:
                self.tmo_limit = tmo_wr_v
        elif tick and self.dly:
            self.dly -= 1
        if not run:
            self.sleeping = 0
        self.divc = divc_n
        self.bubble = bubble_n

    def _apply_host_write(self, off: int, v: int) -> None:
        if off < 0x20:
            self.imem[off] = v & 0xFFFF
        elif off == isa.E_CLKDIV:
            self.cfg_div = v & 0xFFFF
        elif off == isa.E_EXECCTRL:
            self.wrap_bot, self.wrap_top = v & 31, (v >> 8) & 31
            self.start_pc, self.jmp_src, self.sleep_en = (v >> 16) & 31, (v >> 24) & 31, (v >> 31) & 1
        elif off == isa.E_SHIFTCTRL:
            self.in_right, self.out_right, self.autopush, self.autopull = v & 1, (v >> 1) & 1, (v >> 2) & 1, (v >> 3) & 1
            self.push_th, self.pull_th = (v >> 4) & 31, (v >> 9) & 31
            self.side_cnt, self.side_pindir = (v >> 14) & 3, (v >> 16) & 1
        elif off == isa.E_PINCTRL:
            self.out_base, self.out_cnt, self.set_base = v & 31, (v >> 5) & 63, (v >> 11) & 31
            self.set_cnt, self.side_base, self.in_base = (v >> 16) & 7, (v >> 19) & 31, (v >> 24) & 31
        elif off == isa.E_PINMASK:
            self.mask = v & M20
        elif off == isa.E_TIMEOUT:
            self.tmo_limit = v & 0xFFFF
        elif off == isa.E_STATUS:
            self.tmo_sticky = 0
        elif off == isa.E_X:
            self.x = v
        elif off == isa.E_Y:
            self.y = v
        elif off == isa.E_POUT:
            self.pout = v & M20
        elif off == isa.E_POE:
            self.poe = v & M20
        elif 0x30 <= off < 0x38:
            self.tt[off - 0x30], self.sel[off - 0x30] = v & 0xFFFF, v >> 16
        elif 0x38 <= off < 0x40:
            k = off - 0x38
            self.c_reg[k], self.c_tick[k], self.c_pen[k], self.c_pin[k] = v & 1, (v >> 1) & 1, (v >> 2) & 1, (v >> 3) & 31

    def state(self) -> dict:
        return {"pc": self.pc, "x": self.x, "y": self.y, "isr": self.isr, "osr": self.osr,
                "isr_cnt": self.isr_cnt, "osr_cnt": self.osr_cnt, "dly": self.dly, "pout": self.pout,
                "poe": self.poe, "tmo_flag": self.tmo_flag, "sleeping": self.sleeping, "tmo_sticky": self.tmo_sticky,
                "tx_level": self.txf.level, "rx_level": self.rxf.level}
