// The assembler (tools/pasm.py), in JavaScript. test/unit/test_playground.py checks
// that both give the same register writes for every example program.
"use strict";
(function (root) {
  const OP = { jmp: 0, wait: 1, in: 2, out: 3, pushpull: 4, mov: 5, evt: 6, set: 7 };
  const JMP = { "": 0, always: 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, pin: 5, "!osre": 6, timeout: 7 };
  const WAIT = { gpio: 0, pin: 1, evt: 2, lut: 3 };
  const IN = { pins: 0, x: 1, y: 2, null: 3, lut: 4, evts: 5, isr: 6, osr: 7 };
  const OUT = { pins: 0, x: 1, y: 2, null: 3, pindirs: 4, pc: 5, isr: 6 };
  const MOVD = { pins: 0, x: 1, y: 2, pindirs: 3, timeout: 4, pc: 5, isr: 6, osr: 7 };
  const MOVS = { pins: 0, x: 1, y: 2, null: 3, lut: 4, status: 5, isr: 6, osr: 7 };
  const EVT = { set: 0, clr: 1, setwait: 2, waitclr: 3 };
  const SETD = { pins: 0, x: 1, y: 2, pindirs: 4 };
  const LUTSRC = { out0: 6, side0: 7 };
  for (let i = 0; i < 6; i++) LUTSRC["in" + i] = i;
  for (let i = 0; i < 8; i++) LUTSRC["l" + i] = 8 + i;

  class AsmError extends Error {}
  const fail = (m) => { throw new AsmError(m); };

  // Constant expressions with Python's precedence: | ^ & shifts +- */% unary
  function evaluate(text, lookup) {
    const toks = text.match(/0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d+|[A-Za-z_]\w*|<<|>>|[-+*/%&|^~()]|\S/g) || [];
    let i = 0;
    const levels = [["|"], ["^"], ["&"], ["<<", ">>"], ["+", "-"], ["*", "/", "%"]];
    const f = {
      "|": (a, b) => a | b, "^": (a, b) => a ^ b, "&": (a, b) => a & b,
      "<<": (a, b) => a * 2 ** b, ">>": (a, b) => Math.floor(a / 2 ** b),
      "+": (a, b) => a + b, "-": (a, b) => a - b, "*": (a, b) => a * b,
      "/": (a, b) => a / b, "%": (a, b) => ((a % b) + b) % b,
    };
    function unary() {
      const t = toks[i++];
      if (t === "-") return -unary();
      if (t === "+") return unary();
      if (t === "~") return ~unary();
      if (t === "(") {
        const v = level(0);
        if (toks[i++] !== ")") fail(`missing ) in "${text}"`);
        return v;
      }
      if (t !== undefined && /^\d/.test(t)) return Number(t.replace(/_/g, ""));
      if (t !== undefined && /^[A-Za-z_]/.test(t)) return lookup(t);
      return fail(`expected a number or constant expression, got "${text}"`);
    }
    function level(n) {
      if (n === levels.length) return unary();
      let v = level(n + 1);
      while (levels[n].includes(toks[i])) v = f[toks[i++]](v, level(n + 1));
      return v;
    }
    const v = level(0);
    if (i !== toks.length) fail(`expected a number or constant expression, got "${text}"`);
    return Math.trunc(v);
  }

  function compileLut(expr) {
    const e = expr.toLowerCase().replace(/!/g, "~");
    const names = [...new Set(e.match(/\b(in[0-5]|out0|side0|l[0-7])\b/g) || [])].sort((a, b) => LUTSRC[a] - LUTSRC[b]);
    if (names.length > 4) fail(`a LUT has 4 inputs, this uses ${names.length}: ${expr}`);
    let sel = 0, tt = 0;
    names.forEach((n, i) => { sel |= LUTSRC[n] << (4 * i); });
    for (let idx = 0; idx < 16; idx++) {
      const v = evaluate(e, (n) => names.includes(n) ? (idx >> names.indexOf(n)) & 1
        : fail(`unknown LUT input "${n}" (use in0-in5, out0, side0, l0-l7)`));
      tt |= (v & 1) << idx;
    }
    return { tt, sel: sel >>> 0 };
  }

  function assemble(text, defines) {
    const img = {
      name: "", words: [], lines: [], clkdiv: 1, wrapBot: 0, wrapTop: null, start: 0, jmpSrc: 0, sleep: 0,
      inRight: 0, outRight: 0, autopush: 0, autopull: 0, pushTh: 0, pullTh: 0, sideCount: 0, sidePindir: 0,
      outBase: 0, outCount: 0, setBase: 0, setCount: 0, sideBase: 0, inBase: 0, mask: 0, timeout: 0,
      pout: 0, poe: 0, luts: {}, labels: {},
    };
    const defs = Object.assign(Object.create(null), defines || {});
    const fixed = new Set(Object.keys(defines || {}));
    const num = (t) => evaluate(t, (n) => n in defs ? defs[n] : fail(`unknown name "${n}"`));
    const pin = (t) => /^[pP]\d+$/.test(t.trim()) ? Number(t.trim().slice(1)) : num(t);
    const key = (table, t, what) => {
      const k = t.trim().toLowerCase();
      if (!Object.hasOwn(table, k)) fail(`unknown ${what} "${k}" (one of ${Object.keys(table).filter(Boolean).join(", ")})`);
      return table[k];
    };
    const target = (t) => Object.hasOwn(img.labels, t.trim()) ? img.labels[t.trim()] : num(t);

    function directive(line, pc) {
      const [, d0, rest0] = line.match(/^(\S+)\s*(.*)$/);
      const d = d0.toLowerCase(), rest = rest0.trim(), toks = rest.replace(/,/g, " ").split(/\s+/).filter(Boolean);
      const need = (n) => { if (toks.length < n) fail(`${d} needs ${n} value${n > 1 ? "s" : ""}`); };
      if (d === ".program") img.name = rest;
      else if (d === ".define") {
        const m = rest.match(/^(\S+)\s+(.+)$/) || fail(".define needs a name and a value");
        if (!fixed.has(m[1])) defs[m[1]] = num(m[2]);
      } else if (d === ".clkdiv") { need(1); img.clkdiv = num(rest); }
      else if (d === ".wrap_target") img.wrapBot = pc;
      else if (d === ".wrap") img.wrapTop = pc - 1;
      else if (d === ".origin") img.start = rest ? num(rest) : pc;
      else if (d === ".in_shift" || d === ".out_shift") {
        need(1);
        const right = +(toks[0].toLowerCase() === "right"), auto = (toks[1] || "").toLowerCase();
        const th = (toks.length > 2 ? num(toks[2]) : 32) & 31;
        if (d === ".in_shift") { img.inRight = right; img.autopush = +(auto === "autopush"); img.pushTh = th; }
        else { img.outRight = right; img.autopull = +(auto === "autopull"); img.pullTh = th; }
      } else if (d === ".side_set") {
        need(1);
        img.sideCount = num(toks[0]);
        img.sidePindir = +((toks[1] || "").toLowerCase() === "pindirs");
        if (img.sideCount > 2) fail(".side_set count must be 0 to 2");
      } else if (d === ".out_pins") { need(2); img.outBase = pin(toks[0]); img.outCount = num(toks[1]); }
      else if (d === ".set_pins") { need(2); img.setBase = pin(toks[0]); img.setCount = num(toks[1]); }
      else if (d === ".side_pins") { need(1); img.sideBase = pin(toks[0]); }
      else if (d === ".in_pins") { need(1); img.inBase = pin(toks[0]); }
      else if (d === ".jmp_pin") {
        need(1);
        const t = toks[0];
        img.jmpSrc = /^[lL]\d+$/.test(t) ? 20 + +t.slice(1) : /^[eE]\d+$/.test(t) ? 28 + +t.slice(1) : pin(t);
      } else if (d === ".own") {
        for (const part of toks) {
          const [a, b] = part.includes("-") ? part.split("-").map(pin) : [pin(part), pin(part)];
          for (let p = a; p <= b; p++) img.mask |= 1 << p;
        }
      } else if (d === ".timeout") { need(1); img.timeout = num(rest); }
      else if (d === ".sleep") img.sleep = 1;
      else if (d === ".init_pins") { need(2); img.pout = num(toks[0]); img.poe = num(toks[1]); }
      else if (d === ".lut") {
        const m = rest.match(/^(\d+)\s*=\s*(.+)$/) || fail(".lut <n> = <expression> [registered] [tick] [pin <p>]");
        let body = m[2], pinNo = null;
        const mp = body.match(/\bpin\s+(\S+)\s*$/);
        if (mp) { pinNo = pin(mp[1]); body = body.slice(0, mp.index); }
        const flag = (f) => { const r = new RegExp(`\\b${f}\\b`); const h = r.test(body); body = body.replace(r, ""); return +h; };
        const registered = flag("registered"), tick = flag("tick");
        img.luts[+m[1]] = { ...compileLut(body.trim()), registered, tick, pinEn: +(pinNo !== null), pin: pinNo || 0 };
      } else fail(`unknown directive ${d}`);
    }

    function encode(mn, args) {
      const need = (n, form) => { if (args.length < n) fail(`write it as: ${form}`); };
      const words = args.join(" ").split(/\s+/).filter(Boolean);
      switch (mn) {
        case "nop": return OP.mov << 13 | MOVD.y << 5 | MOVS.y;
        case "jmp": {
          need(1, "jmp [condition,] label");
          const [c, t] = args.length === 1 ? ["", args[0]] : args;
          return OP.jmp << 13 | key(JMP, c, "jump condition") << 5 | target(t) & 31;
        }
        case "wait": {
          if (words.length < 3) fail("write it as: wait <0|1> <gpio|pin|evt|lut> <index> [clear]");
          const src = key(WAIT, words[1], "wait source"), clear = +((words[3] || "").toLowerCase() === "clear");
          if (clear && src !== WAIT.evt) fail("clear only applies to wait ... evt");
          return OP.wait << 13 | (num(words[0]) & 1) << 7 | src << 5 | clear << 4 | pin(words[2]) & 31;
        }
        case "in": case "out": {
          need(2, `${mn} <${mn === "in" ? "source" : "destination"}>, <bits>`);
          const n = num(args[1]);
          if (n < 1 || n > 32) fail(`${mn} moves 1 to 32 bits`);
          return OP[mn] << 13 | key(mn === "in" ? IN : OUT, args[0], `${mn} operand`) << 5 | n & 31;
        }
        case "push": case "pull": {
          const f = words.map((w) => w.toLowerCase());
          return OP.pushpull << 13 | +(mn === "pull") << 7 | +(f.includes("iffull") || f.includes("ifempty")) << 6
            | +!f.includes("noblock") << 5;
        }
        case "mov": {
          need(2, "mov <destination>, <source>");
          let s = args[1].trim().toLowerCase(), op = 0;
          if (/^[~!]/.test(s)) { op = 1; s = s.slice(1).trim(); }
          else if (s.startsWith("::")) { op = 2; s = s.slice(2).trim(); }
          else if (s.endsWith("+1")) { op = 3; s = s.slice(0, -2).trim(); }
          return OP.mov << 13 | key(MOVD, args[0], "mov destination") << 5 | op << 3 | key(MOVS, s, "mov source");
        }
        case "evt":
          if (words.length < 2) fail("write it as: evt <set|clr|setwait|waitclr> <index>");
          return OP.evt << 13 | key(EVT, words[0], "evt operation") << 6 | num(words[1]) & 7;
        case "set": {
          need(2, "set <destination>, <0-31>");
          const v = num(args[1]);
          if (v < 0 || v > 31) fail("set takes a value from 0 to 31");
          return OP.set << 13 | key(SETD, args[0], "set destination") << 5 | v;
        }
        default: return fail(`unknown instruction "${mn}"`);
      }
    }

    const lines = [];
    text.split(/\r?\n/).forEach((raw, i) => {
      const line = raw.split(/[;#]|\/\//, 1)[0].trim();
      if (line) lines.push([i + 1, line]);
    });
    let pc = 0;
    for (const e of lines) {
      let m;
      while ((m = e[1].match(/^([A-Za-z_]\w*):\s*(.*)$/))) { img.labels[m[1]] = pc; e[1] = m[2]; }
      if (e[1] && !e[1].startsWith(".")) pc++;
    }
    pc = 0;
    for (const [n, line0] of lines) {
      try {
        let line = line0, delay = 0, side = null, m;
        if (!line) continue;
        if (line.startsWith(".")) { directive(line, pc); continue; }
        if ((m = line.match(/\[\s*([^\]]+)\]\s*$/))) { delay = num(m[1]); line = line.slice(0, m.index); }
        if ((m = line.match(/\bside\s+(.+?)\s*$/))) { side = num(m[1]); line = line.slice(0, m.index); }
        line = line.trim();
        const sp = line.search(/\s/), mn = (sp < 0 ? line : line.slice(0, sp)).toLowerCase();
        const argText = sp < 0 ? "" : line.slice(sp).trim();
        const word = encode(mn, argText ? argText.split(",") : []);
        const dbits = 5 - img.sideCount;
        if (delay < 0 || delay >= 1 << dbits) fail(`the longest delay here is ${(1 << dbits) - 1}`);
        if (side !== null && !img.sideCount) fail("a side value needs .side_set first");
        img.words.push(word | (((side || 0) & ((1 << img.sideCount) - 1)) << dbits | delay) << 8);
        img.lines.push(n);
        pc++;
      } catch (e) {
        if (e instanceof AsmError && e.line === undefined) e.line = n;
        throw e;
      }
    }
    if (img.words.length > 32) {
      const e = new AsmError(`this program has ${img.words.length} instructions; an engine holds 32`);
      e.line = img.lines[32];
      throw e;
    }
    return img;
  }

  /** Register writes (offset, value) that load an image, pin ownership last. */
  function writes(img) {
    const top = img.wrapTop !== null ? img.wrapTop : Math.max(img.words.length - 1, 0);
    const w = img.words.map((v, i) => [i, v]);
    w.push([0x20, img.clkdiv],
      [0x21, (img.wrapBot | top << 8 | img.start << 16 | img.jmpSrc << 24 | img.sleep << 31) >>> 0],
      [0x22, img.inRight | img.outRight << 1 | img.autopush << 2 | img.autopull << 3 | img.pushTh << 4
        | img.pullTh << 9 | img.sideCount << 14 | img.sidePindir << 16],
      [0x23, img.outBase | img.outCount << 5 | img.setBase << 11 | img.setCount << 16 | img.sideBase << 19 | img.inBase << 24],
      [0x25, img.timeout], [0x2D, img.pout], [0x2E, img.poe]);
    for (let k = 0; k < 8; k++) {
      const l = img.luts[k];
      if (l) w.push([0x30 + k, (l.sel << 16 | l.tt) >>> 0]);
      w.push([0x38 + k, l ? l.registered | l.tick << 1 | l.pinEn << 2 | l.pin << 3 : 0]);
    }
    w.push([0x24, img.mask]);
    return w;
  }

  root.pasm = { assemble, writes, AsmError };
})(typeof module !== "undefined" ? module.exports : (window.PE = window.PE || {}));
