// The chip, clock by clock, in JavaScript: a port of tools/pe_model.py (which is
// itself compared with the RTL on every clock). test/unit/test_playground.py runs
// random programs through both. Chip adds the pin synchronisers, pin ownership and
// event flags of src/project.v.
"use strict";
(function (root) {
  const M20 = 0xFFFFF;
  const rotl20 = (v, b) => { b %= 20; v &= M20; return (v << b | v >>> (20 - b)) & M20; };
  // (the low 12 bits of v << b are lost for b > 12, so rotate in two steps)
  const rol = (v, b) => b > 10 ? rotl20(rotl20(v, 10), b - 10) : rotl20(v, b);
  // the hardware's windows are built from a 40-bit shift, so bases of 20-31 run off the end
  const winL = (v, b) => b < 20 ? rol(v, b) : (v << (b - 20)) & M20;
  const winR = (v, b) => b < 20 ? rol(v, 20 - b) : (v & M20) >>> (b - 20);
  const lomask = (n) => n >= 32 ? 0xFFFFFFFF : (2 ** n - 1) >>> 0;
  const winWrite = (cur, d, base, n) => { const m = winL(lomask(n) & M20, base); return cur & ~m & M20 | winL(d, base) & m; };
  const shl = (v, n) => n >= 32 ? 0 : (v << n) >>> 0;
  const shr = (v, n) => n >= 32 ? 0 : v >>> n;
  function rev32(v) { let r = 0; for (let i = 0; i < 32; i++) r = (r << 1 | (v >>> i & 1)) >>> 0; return r; }

  class Engine {
    constructor() {
      this.imem = new Uint16Array(32);
      this.div = 1; this.wrapBot = 0; this.wrapTop = 31; this.start = 0; this.jmpSrc = 0; this.sleepEn = 0;
      this.inRight = this.outRight = this.autopush = this.autopull = this.pushTh = this.pullTh = 0;
      this.sideCnt = this.sidePindir = 0;
      this.outBase = this.outCnt = this.setBase = this.setCnt = this.sideBase = this.inBase = 0;
      this.mask = 0; this.tmoLimit = 0;
      this.tt = new Uint16Array(8); this.sel = new Uint16Array(8); this.ctl = new Uint8Array(8);
      this.q = 0;
      this.pc = this.x = this.y = this.isr = this.osr = this.isrCnt = 0; this.osrCnt = 32;
      this.dly = this.divc = this.tmoc = this.tmoFlag = this.tmoSticky = 0;
      this.evtWait = this.sleeping = this.stalled = this.pout = this.poe = 0;
      this.tx = []; this.rx = [];
      this.evSet = this.evClr = 0;
      this.exec = false;                 // did an instruction execute on the last clock?
      this.queue = []; this.popReq = false; this.run = 0;
    }

    /** A host register write; it takes effect on the next clock. */
    write(off, v) { this.queue.push([off, v >>> 0]); }

    /** Take a word out of the RX FIFO on the next clock. */
    pop() { this.popReq = true; return this.rx.length ? this.rx[0] : 0; }

    lutF(pins) {
      const ext = winR(pins, this.inBase) & 0x3F | (winR(this.pout, this.outBase) & 1) << 6
        | (winR(this.pout, this.sideBase) & 1) << 7;
      const src = ext | this.q << 8;
      let f = 0;
      for (let k = 0; k < 8; k++) {
        const s = this.sel[k];
        const idx = src >> (s & 15) & 1 | (src >> (s >> 4 & 15) & 1) << 1 | (src >> (s >> 8 & 15) & 1) << 2 | (src >> (s >> 12) & 1) << 3;
        f |= (this.tt[k] >> idx & 1) << k;
      }
      return f;
    }

    lutOut(f) {
      let o = 0;
      for (let k = 0; k < 8; k++) o |= ((this.ctl[k] & 1 ? this.q : f) >> k & 1) << k;
      return o;
    }

    /** Pin values driven now (LUTs may override OUT's value). */
    pinOut(pins) {
      const o = this.lutOut(this.lutF(pins));
      let v = this.pout;
      for (let k = 0; k < 8; k++) {
        const p = this.ctl[k] >> 3;
        if (this.ctl[k] & 4 && p < 20) v = v & ~(1 << p) | (o >> k & 1) << p;
      }
      return v;
    }

    status() {
      const t = this.tx.length, r = this.rx.length;
      return (t | +(t === 4) << 3 | +(t === 0) << 4 | r << 8 | +(r === 4) << 11 | +(r === 0) << 12 | this.run << 16
        | this.stalled << 17 | this.tmoFlag << 18 | this.sleeping << 19 | this.tmoSticky << 20 | this.pc << 24) >>> 0;
    }

    clock(pins, ev, run, restart) {
      this.run = run;
      const sc = this.sideCnt === 3 ? 2 : this.sideCnt;
      const lutF = this.lutF(pins), lut = this.lutOut(lutF);
      const tick = !!run && !this.sleeping && (this.div <= 1 || this.divc === this.div - 1);
      const ins = this.imem[this.pc], op = ins >> 13, ds = ins >> 8 & 31;
      const wake = this.sleeping && op === 1;
      let exec = false, stall = false, txPop = false, rxPush = false, evs = 0, evc = 0, n = null;

      if ((tick && this.dly === 0) || wake) {
        const sideV = sc === 1 ? ds >> 4 : sc === 2 ? ds >> 3 : 0;
        const delayV = sc === 1 ? ds & 15 : sc === 2 ? ds & 7 : ds;
        const nbits = (ins & 31) || 32, pushThr = this.pushTh || 32, pullThr = this.pullTh || 32;
        const inWin = winR(pins, this.inBase), a = ins >> 5 & 7;
        n = {
          pc: this.pc === this.wrapTop ? this.wrapBot : this.pc + 1 & 31, x: this.x, y: this.y, isr: this.isr, osr: this.osr,
          isrCnt: this.isrCnt, osrCnt: this.osrCnt, pout: this.pout, poe: this.poe, tmoc: this.tmoc, tmoFlag: this.tmoFlag,
          evtWait: this.evtWait, sleep: 0, rxDin: this.isr, tmo: null, delay: delayV,
        };
        const src = (s, mov) => [inWin, this.x, this.y, 0, lut, mov ? this.status() : ev, this.isr, this.osr][s];
        let waitOk = false;
        switch (op) {
          case 0: {
            let j;
            if (a === 0) j = true;
            else if (a === 1) j = this.x === 0;
            else if (a === 2) { j = this.x !== 0; n.x = (this.x - 1) >>> 0; }
            else if (a === 3) j = this.y === 0;
            else if (a === 4) { j = this.y !== 0; n.y = (this.y - 1) >>> 0; }
            else if (a === 5) j = !!((pins | lut << 20 | (ev & 15) << 28) >>> this.jmpSrc & 1);
            else if (a === 6) j = this.osrCnt < pullThr;
            else j = !!this.tmoFlag;
            if (j) n.pc = ins & 31;
            break;
          }
          case 1: {
            const s = ins >> 5 & 3, idx = ins & 31;
            const v = s === 0 ? (idx < 20 ? pins >> idx & 1 : 0) : s === 1 ? (idx < 20 ? inWin >> idx & 1 : 0)
              : s === 2 ? ev >> (idx & 7) & 1 : lut >> (idx & 7) & 1;
            waitOk = v === (ins >> 7 & 1);
            if (waitOk) {
              n.tmoFlag = 0; n.tmoc = 0;
              if (s === 2 && ins >> 4 & 1) evc |= 1 << (ins & 7);
            } else if (this.tmoLimit !== 0 && this.tmoc === this.tmoLimit - 1) { n.tmoFlag = 1; n.tmoc = 0; }
            else { stall = true; n.tmoc = this.tmoc + 1 & 0xFFFF; n.sleep = +(this.sleepEn && this.tmoLimit === 0); }
            break;
          }
          case 2: {
            const v = src(a, false) >>> 0;
            const shf = this.inRight ? (nbits === 32 ? v : (shr(this.isr, nbits) | shl(v, 32 - nbits)) >>> 0)
              : (shl(this.isr, nbits) | v & lomask(nbits)) >>> 0;
            const cnt = Math.min(this.isrCnt + nbits, 32);
            if (this.autopush && cnt >= pushThr) {
              if (this.rx.length === 4) stall = true;
              else { rxPush = true; n.rxDin = shf; n.isr = 0; n.isrCnt = 0; }
            } else { n.isr = shf; n.isrCnt = cnt; }
            break;
          }
          case 3: {
            const refill = this.autopull && this.osrCnt >= pullThr;
            if (refill && !this.tx.length) { stall = true; break; }
            const o = refill ? this.tx[0] : this.osr;
            txPop = !!refill;
            const d = this.outRight ? (o & lomask(nbits)) >>> 0 : shr(o, 32 - nbits);
            n.osr = this.outRight ? shr(o, nbits) : shl(o, nbits);
            n.osrCnt = Math.min((refill ? 0 : this.osrCnt) + nbits, 32);
            const w = Math.min(nbits, this.outCnt);
            if (a === 0) n.pout = winWrite(this.pout, d & M20, this.outBase, w);
            else if (a === 1) n.x = d;
            else if (a === 2) n.y = d;
            else if (a === 4) n.poe = winWrite(this.poe, d & M20, this.outBase, w);
            else if (a === 5) n.pc = d & 31;
            else if (a === 6) { n.isr = d; n.isrCnt = nbits; }
            break;
          }
          case 4: {
            const cond = ins >> 6 & 1, block = ins >> 5 & 1;
            if (!(ins >> 7 & 1)) {
              if (cond && this.isrCnt < pushThr) break;
              if (this.rx.length === 4) { if (block) stall = true; else { n.isr = 0; n.isrCnt = 0; } }
              else { rxPush = true; n.isr = 0; n.isrCnt = 0; }
            } else {
              if (cond && this.osrCnt < pullThr) break;
              if (!this.tx.length) { if (block) stall = true; else { n.osr = this.x; n.osrCnt = 0; } }
              else { txPop = true; n.osr = this.tx[0]; n.osrCnt = 0; }
            }
            break;
          }
          case 5: {
            const v = src(ins & 7, true) >>> 0, mo = ins >> 3 & 3;
            const m = mo === 0 ? v : mo === 1 ? ~v >>> 0 : mo === 2 ? rev32(v) : (v + 1) >>> 0;
            if (a === 0) n.pout = winWrite(this.pout, m & M20, this.outBase, this.outCnt);
            else if (a === 1) n.x = m;
            else if (a === 2) n.y = m;
            else if (a === 3) n.poe = winWrite(this.poe, m & M20, this.outBase, this.outCnt);
            else if (a === 4) n.tmo = m & 0xFFFF;
            else if (a === 5) n.pc = m & 31;
            else if (a === 6) { n.isr = m; n.isrCnt = 0; }
            else { n.osr = m; n.osrCnt = 0; }
            break;
          }
          case 6: {
            const e = ins >> 6 & 3, bit = 1 << (ins & 7);
            if (e === 0) evs |= bit;
            else if (e === 1) evc |= bit;
            else if (e === 2) {
              if (!this.evtWait) { evs |= bit; n.evtWait = 1; stall = true; }
              else if (ev & bit) stall = true;
              else n.evtWait = 0;
            } else if (ev & bit) evc |= bit;
            else stall = true;
            break;
          }
          default: {
            const v = ins & 31;
            if (a === 0) n.pout = winWrite(this.pout, v, this.setBase, this.setCnt);
            else if (a === 1) n.x = v;
            else if (a === 2) n.y = v;
            else if (a === 4) n.poe = winWrite(this.poe, v, this.setBase, this.setCnt);
          }
        }
        if (stall) {
          n.pc = this.pc; n.x = this.x; n.y = this.y; n.isr = this.isr; n.osr = this.osr;
          n.isrCnt = this.isrCnt; n.osrCnt = this.osrCnt; n.pout = this.pout; n.poe = this.poe; n.delay = 0;
        }
        if (sc) {
          if (this.sidePindir) n.poe = winWrite(n.poe, sideV, this.sideBase, sc);
          else n.pout = winWrite(n.pout, sideV, this.sideBase, sc);
        }
        exec = (tick && this.dly === 0) || waitOk;
      }
      this.exec = exec;
      this.evSet = exec ? evs : 0;
      this.evClr = exec ? evc : 0;

      // ---- clock edge
      const writes = this.queue, pop = this.popReq;
      this.queue = []; this.popReq = false;
      if (restart) { this.tx = []; this.rx = []; }
      else {
        const txFull = this.tx.length === 4, rxHad = this.rx.length > 0;
        if (exec && txPop) this.tx.shift();
        for (const [o, v] of writes) if (o === 0x2B && !txFull) this.tx.push(v);
        if (pop && rxHad) this.rx.shift();
        if (exec && rxPush) this.rx.push(n.rxDin);
      }
      if (restart) this.q = 0;
      else {
        let load = 0;
        for (let k = 0; k < 8; k++) if (!(this.ctl[k] & 2) || tick) load |= 1 << k;
        this.q = this.q & ~load | lutF & load;
      }
      const divc = !run || restart || this.sleeping || tick ? 0 : this.divc + 1 & 0xFFFF;
      for (const [o, v] of writes) this._apply(o, v);
      if (restart) {
        this.pc = this.start; this.x = this.y = this.isr = this.osr = 0; this.isrCnt = 0; this.osrCnt = 32;
        this.dly = this.tmoc = this.tmoFlag = this.evtWait = this.sleeping = this.stalled = this.tmoSticky = 0;
      } else if (exec) {
        this.pc = n.pc; this.x = n.x; this.y = n.y; this.isr = n.isr; this.osr = n.osr;
        this.isrCnt = n.isrCnt; this.osrCnt = n.osrCnt; this.pout = n.pout; this.poe = n.poe;
        this.tmoc = n.tmoc; this.tmoFlag = n.tmoFlag; this.evtWait = n.evtWait;
        if (op === 1 && n.tmoFlag && !stall) this.tmoSticky = 1;
        this.stalled = +stall; this.sleeping = n.sleep; this.dly = n.delay;
        if (n.tmo !== null && !stall) this.tmoLimit = n.tmo;
      } else if (tick && this.dly) this.dly--;
      if (!run) this.sleeping = 0;
      this.divc = divc;
    }

    _apply(o, v) {
      if (o < 0x20) { this.imem[o] = v; return; }
      switch (o) {
        case 0x20: this.div = v & 0xFFFF; break;
        case 0x21: this.wrapBot = v & 31; this.wrapTop = v >>> 8 & 31; this.start = v >>> 16 & 31; this.jmpSrc = v >>> 24 & 31; this.sleepEn = v >>> 31; break;
        case 0x22:
          this.inRight = v & 1; this.outRight = v >> 1 & 1; this.autopush = v >> 2 & 1; this.autopull = v >> 3 & 1;
          this.pushTh = v >> 4 & 31; this.pullTh = v >> 9 & 31; this.sideCnt = v >> 14 & 3; this.sidePindir = v >> 16 & 1; break;
        case 0x23:
          this.outBase = v & 31; this.outCnt = v >> 5 & 63; this.setBase = v >> 11 & 31; this.setCnt = v >> 16 & 7;
          this.sideBase = v >> 19 & 31; this.inBase = v >> 24 & 31; break;
        case 0x24: this.mask = v & M20; break;
        case 0x25: this.tmoLimit = v & 0xFFFF; break;
        case 0x26: this.x = v; break;
        case 0x27: this.y = v; break;
        case 0x2A: this.tmoSticky = 0; break;
        case 0x2D: this.pout = v & M20; break;
        case 0x2E: this.poe = v & M20; break;
        default:
          if (o >= 0x30 && o < 0x38) { this.tt[o - 0x30] = v & 0xFFFF; this.sel[o - 0x30] = v >>> 16; }
          else if (o >= 0x38 && o < 0x40) this.ctl[o - 0x38] = v & 0xFF;
      }
    }

    state() {
      return [this.pc, this.x, this.y, this.isr, this.osr, this.isrCnt, this.osrCnt, this.dly, this.pout, this.poe,
        this.tmoFlag, this.sleeping, this.tmoSticky, this.tx.length, this.rx.length, this.evSet, this.evClr];
    }
  }

  /** Three engines, their pins and event flags, and the wires on the board. */
  class Chip {
    constructor(board) {
      this.e = [new Engine(), new Engine(), new Engine()];
      this.run = [0, 0, 0]; this.restart = [0, 0, 0];
      this.events = 0; this.s1 = this.s2 = 0; this.now = 0;
      this.net = Array.from({ length: 20 }, (_, p) => 1 << p);     // pins joined to each pin
      for (const group of board.nets || []) {
        const m = group.reduce((a, p) => a | this.net[p], 0);
        for (let p = 0; p < 20; p++) if (m >> p & 1) this.net[p] = m;
      }
      this.pull = (board.pullUps || []).reduce((a, p) => a | this.net[p], 0);
      this.extEn = 0; this.extVal = 0;                             // what an outside device drives
      this.level = 0; this.oe = 0;
      this.settle();
    }

    load(e, img) { for (const [o, v] of root.pasm.writes(img)) this.e[e].write(o, v); }

    start(e) { this.run[e] = 1; this.restart[e] = 1; }

    /** An outside device drives (0 or 1) or releases (null) a pin. */
    drive(pin, v) {
      const b = 1 << pin;
      this.extEn = v === null ? this.extEn & ~b : this.extEn | b;
      this.extVal = v ? this.extVal | b : this.extVal & ~b;
    }

    /** Resolve every wire: anything driving low wins, then high, then the pull-up. */
    settle() {
      let val = 0, oe = 0;
      for (const e of this.e) {                                    // highest owner wins
        const v = e.pinOut(this.s2);
        val = val & ~e.mask | v & e.mask; oe = oe & ~e.mask | e.poe & e.mask;
      }
      const outs = 0x7F00, en = oe & 0xFF | outs;                  // P8-P14 always drive
      const lo = en & ~val | this.extEn & ~this.extVal, hi = en & val | this.extEn & this.extVal;
      let level = 0;
      for (let p = 0; p < 20; p++) {
        const m = this.net[p];
        if (lo & m ? 0 : hi & m ? 1 : this.pull >> p & 1) level |= 1 << p;
      }
      this.oe = oe & 0xFF | outs; this.val = val; this.level = level;
      this.raw = level & ~outs | val & outs;                       // outputs read back what they drive
    }

    clock() {
      let set = 0, clr = 0;
      const pins = this.s2;
      for (let i = 0; i < 3; i++) {
        this.e[i].clock(pins, this.events, this.run[i], this.restart[i]);
        set |= this.e[i].evSet; clr |= this.e[i].evClr;
        this.restart[i] = 0;
      }
      this.s2 = this.s1; this.s1 = this.raw;
      this.events = this.events & ~clr | set;
      this.now++;
      this.settle();
    }
  }

  root.Engine = Engine;
  root.Chip = Chip;
})(typeof module !== "undefined" ? (module.exports = Object.assign(module.exports, require("./pasm.js"))) : (window.PE = window.PE || {}));
