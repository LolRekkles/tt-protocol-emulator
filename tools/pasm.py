#!/usr/bin/env python3
"""pasm: assembler for the Protocol Emulator engines.

    python3 tools/pasm.py programs/uart_tx.pasm            # print listing
    python3 tools/pasm.py programs/uart_tx.pasm -o out.json  # write loadable JSON

A program assembles to an `Image`: 32 instruction words plus the engine
configuration registers (clock divider, pin windows, shift control, LUTs...).
`Image.writes()` gives the (offset, value) register writes that load it.
See docs/reference.md for the language.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pe_isa as isa  # noqa: E402


class AsmError(Exception):
    pass


@dataclass
class Lut:
    expr: str = "0"
    tt: int = 0
    sel: int = 0
    registered: int = 0
    tick_clk: int = 0
    pin_en: int = 0
    pin: int = 0


@dataclass
class Image:
    name: str = ""
    words: list[int] = field(default_factory=list)
    clkdiv: int = 1
    wrap_bottom: int = 0
    wrap_top: int | None = None
    start_pc: int = 0
    jmp_src: int = 0
    sleep_en: int = 0
    in_right: int = 0
    out_right: int = 0
    autopush: int = 0
    autopull: int = 0
    push_th: int = 0
    pull_th: int = 0
    side_count: int = 0
    side_pindir: int = 0
    out_base: int = 0
    out_count: int = 0
    set_base: int = 0
    set_count: int = 0
    side_base: int = 0
    in_base: int = 0
    pin_mask: int = 0
    timeout: int = 0
    pout: int = 0
    poe: int = 0
    luts: dict[int, Lut] = field(default_factory=dict)
    labels: dict[str, int] = field(default_factory=dict)
    defines: dict[str, int] = field(default_factory=dict)
    cmdline_defines: set[str] = field(default_factory=set)
    listing: list[str] = field(default_factory=list)

    # --- register values
    def execctrl(self) -> int:
        top = self.wrap_top if self.wrap_top is not None else max(len(self.words) - 1, 0)
        return isa.pack_execctrl(self.wrap_bottom, top, self.start_pc, self.jmp_src, self.sleep_en)

    def shiftctrl(self) -> int:
        return isa.pack_shiftctrl(self.in_right, self.out_right, self.autopush, self.autopull,
                                  self.push_th, self.pull_th, self.side_count, self.side_pindir)

    def pinctrl(self) -> int:
        return isa.pack_pinctrl(self.out_base, self.out_count, self.set_base, self.set_count,
                                self.side_base, self.in_base)

    def writes(self) -> list[tuple[int, int]]:
        """Register writes (engine-relative offset, value) that load this image."""
        w = [(isa.E_IMEM + i, v) for i, v in enumerate(self.words)]
        w += [(isa.E_CLKDIV, self.clkdiv), (isa.E_EXECCTRL, self.execctrl()),
              (isa.E_SHIFTCTRL, self.shiftctrl()), (isa.E_PINCTRL, self.pinctrl()),
              (isa.E_TIMEOUT, self.timeout), (isa.E_POUT, self.pout), (isa.E_POE, self.poe)]
        for k in range(isa.NUM_LUTS):
            lut = self.luts.get(k)
            if lut is not None:
                w.append((isa.E_LUT + k, lut.sel << 16 | lut.tt))
            w.append((isa.E_LUTCTRL + k, isa.pack_lutctrl(lut.registered, lut.tick_clk, lut.pin_en, lut.pin)
                      if lut else 0))
        w.append((isa.E_PINMASK, self.pin_mask))   # last: take pin ownership once configured
        return w

    def to_json(self) -> dict:
        return {"name": self.name, "words": self.words, "writes": self.writes()}


# ---------------------------------------------------------------- helpers
def _num(tok: str, img: Image) -> int:
    """A number, a .define name, or a constant expression of those (+ - * // % << >> & | ^ ~ ())."""
    tok = tok.strip()
    if tok in img.defines:
        return img.defines[tok]
    try:
        return int(tok, 0)
    except ValueError:
        pass
    names = re.findall(r"[A-Za-z_]\w*", re.sub(r"0[xXbBoO][0-9a-fA-F_]+", "", tok))
    unknown = [n for n in names if n not in img.defines]
    if unknown or re.search(r"[^\w\s+\-*/%<>&|^~()]", tok):
        raise AsmError(f"expected a number or constant expression, got {tok!r}")
    try:
        return int(eval(tok, {"__builtins__": {}}, dict(img.defines)))  # noqa: S307 - names checked above
    except Exception:
        raise AsmError(f"cannot evaluate {tok!r}") from None


def _pin(tok: str, img: Image) -> int:
    tok = tok.strip()
    if tok[:1] in "pP" and tok[1:].isdigit():
        return int(tok[1:])
    return _num(tok, img)


def _pinlist(text: str, img: Image) -> int:
    mask = 0
    for part in re.split(r"[,\s]+", text.strip()):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-")
            for p in range(_pin(a, img), _pin(b, img) + 1):
                mask |= 1 << p
        else:
            mask |= 1 << _pin(part, img)
    return mask


def _jmp_src(tok: str, img: Image) -> int:
    t = tok.strip()
    if t[:1] in "lL" and t[1:].isdigit():
        return 20 + int(t[1:])
    if t[:1] in "eE" and t[1:].isdigit():
        return 28 + int(t[1:])
    return _pin(t, img)


def compile_lut(expr: str) -> tuple[int, int]:
    """Boolean expression over in0..in5, out0, side0, l0..l7 -> (tt, sel)."""
    py = expr.lower().replace("!", "~")
    names = sorted(set(re.findall(r"\b(in[0-5]|out0|side0|l[0-7])\b", py)), key=lambda n: isa.LUT_SRC[n])
    if len(names) > 4:
        raise AsmError(f"LUT expression uses {len(names)} inputs (max 4): {expr}")
    if re.search(r"[^a-z0-9_&|^~()\s]", py.replace("0", "").replace("1", "")):
        raise AsmError(f"bad character in LUT expression: {expr}")
    sel = 0
    for i, n in enumerate(names):
        sel |= isa.LUT_SRC[n] << (4 * i)
    tt = 0
    for idx in range(16):
        env = {n: (idx >> i) & 1 for i, n in enumerate(names)}
        try:
            v = eval(py, {"__builtins__": {}}, env)  # noqa: S307 - names are whitelisted above
        except Exception as e:  # pragma: no cover
            raise AsmError(f"cannot evaluate LUT expression {expr!r}: {e}") from None
        tt |= (v & 1) << idx
    return tt, sel


# ---------------------------------------------------------------- assembler
def _split_mods(line: str, img: Image) -> tuple[str, int | None, int]:
    delay = 0
    m = re.search(r"\[\s*([^\]]+)\]\s*$", line)
    if m:
        delay = _num(m.group(1), img)
        line = line[: m.start()]
    side = None
    m = re.search(r"\bside\s+(.+?)\s*$", line)
    if m:
        side = _num(m.group(1), img)
        line = line[: m.start()]
    return line.strip(), side, delay


def _encode(mn: str, args: list[str], img: Image, pc: int) -> int:
    def target(t: str) -> int:
        t = t.strip()
        if t in img.labels:
            return img.labels[t]
        return _num(t, img)

    def key(table: dict, t: str, what: str) -> int:
        t = t.strip().lower()
        if t not in table:
            raise AsmError(f"unknown {what} {t!r} (expected one of {', '.join(k for k in table if k)})")
        return table[t]

    if mn == "nop":
        return isa.OP["mov"] << 13 | isa.MOV_DST["y"] << 5 | isa.MOV_SRC["y"]
    if mn == "jmp":
        cond, tgt = ("", args[0]) if len(args) == 1 else (args[0], args[1])
        return isa.OP["jmp"] << 13 | key(isa.JMP_COND, cond, "jmp condition") << 5 | (target(tgt) & 31)
    if mn == "wait":
        # wait <pol> <src> <idx> [clear]
        toks = " ".join(args).split()
        if len(toks) < 3:
            raise AsmError("wait needs: wait <0|1> <gpio|pin|evt|lut> <index> [clear]")
        pol, src, idx = _num(toks[0], img), key(isa.WAIT_SRC, toks[1], "wait source"), _pin(toks[2], img)
        clear = 1 if len(toks) > 3 and toks[3].lower() == "clear" else 0
        if clear and src != isa.WAIT_SRC["evt"]:
            raise AsmError("'clear' only applies to wait ... evt")
        return isa.OP["wait"] << 13 | (pol & 1) << 7 | src << 5 | clear << 4 | (idx & 31)
    if mn in ("in", "out"):
        table = isa.IN_SRC if mn == "in" else isa.OUT_DST
        n = _num(args[1], img)
        if not 1 <= n <= 32:
            raise AsmError(f"{mn} bit count must be 1..32")
        return isa.OP[mn] << 13 | key(table, args[0], f"{mn} operand") << 5 | (n & 31)
    if mn in ("push", "pull"):
        flags = [a.strip().lower() for a in " ".join(args).split()]
        cond = 1 if ("iffull" in flags or "ifempty" in flags) else 0
        block = 0 if "noblock" in flags else 1
        return isa.OP["pushpull"] << 13 | (1 if mn == "pull" else 0) << 7 | cond << 6 | block << 5
    if mn == "mov":
        dst, src = args[0].strip().lower(), args[1].strip().lower()
        op = 0
        if src.startswith(("~", "!")):
            op, src = 1, src[1:].strip()
        elif src.startswith("::"):
            op, src = 2, src[2:].strip()
        elif src.endswith("+1"):
            op, src = 3, src[:-2].strip()
        return (isa.OP["mov"] << 13 | key(isa.MOV_DST, dst, "mov destination") << 5 | op << 3
                | key(isa.MOV_SRC, src, "mov source"))
    if mn == "evt":
        toks = " ".join(args).split()
        return isa.OP["evt"] << 13 | key(isa.EVT_OP, toks[0], "evt op") << 6 | (_num(toks[1], img) & 7)
    if mn == "set":
        v = _num(args[1], img)
        if not 0 <= v <= 31:
            raise AsmError("set value must be 0..31")
        return isa.OP["set"] << 13 | key(isa.SET_DST, args[0], "set destination") << 5 | v
    raise AsmError(f"unknown instruction {mn!r}")


def _directive(line: str, img: Image, pc: int) -> None:
    parts = line.split(None, 1)
    d, rest = parts[0].lower(), (parts[1] if len(parts) > 1 else "").strip()
    toks = rest.replace(",", " ").split()
    if d == ".program":
        img.name = rest
    elif d == ".define":
        name, val = rest.split(None, 1)
        if name not in img.cmdline_defines:   # -D on the command line wins
            img.defines[name] = _num(val, img)
    elif d == ".clkdiv":
        img.clkdiv = _num(rest, img)
    elif d == ".wrap_target":
        img.wrap_bottom = pc
    elif d == ".wrap":
        img.wrap_top = pc - 1
    elif d == ".origin":
        img.start_pc = _num(rest, img) if rest else pc
    elif d in (".in_shift", ".out_shift"):
        right = 1 if toks[0].lower() == "right" else 0
        auto = toks[1].lower() if len(toks) > 1 else ""
        th = _num(toks[2], img) if len(toks) > 2 else 32
        if d == ".in_shift":
            img.in_right, img.autopush, img.push_th = right, int(auto == "autopush"), th & 31
        else:
            img.out_right, img.autopull, img.pull_th = right, int(auto == "autopull"), th & 31
    elif d == ".side_set":
        img.side_count = _num(toks[0], img)
        img.side_pindir = int(len(toks) > 1 and toks[1].lower() == "pindirs")
        if img.side_count > 2:
            raise AsmError(".side_set count must be 0..2")
    elif d == ".out_pins":
        img.out_base, img.out_count = _pin(toks[0], img), _num(toks[1], img)
    elif d == ".set_pins":
        img.set_base, img.set_count = _pin(toks[0], img), _num(toks[1], img)
    elif d == ".side_pins":
        img.side_base = _pin(toks[0], img)
    elif d == ".in_pins":
        img.in_base = _pin(toks[0], img)
    elif d == ".jmp_pin":
        img.jmp_src = _jmp_src(toks[0], img)
    elif d == ".own":
        img.pin_mask |= _pinlist(rest, img)
    elif d == ".timeout":
        img.timeout = _num(rest, img)
    elif d == ".sleep":
        img.sleep_en = 1
    elif d == ".init_pins":
        # .init_pins <values-mask> <dirs-mask>
        img.pout, img.poe = _num(toks[0], img), _num(toks[1], img)
    elif d == ".lut":
        m = re.match(r"(\d+)\s*=\s*(.+)$", rest)
        if not m:
            raise AsmError(".lut <n> = <expr> [registered] [tick] [pin <p>]")
        k, body = int(m.group(1)), m.group(2)
        opts = {}
        mp = re.search(r"\bpin\s+(\S+)\s*$", body)
        if mp:
            opts["pin"] = _pin(mp.group(1), img)
            body = body[: mp.start()]
        for flag in ("registered", "tick"):
            if re.search(rf"\b{flag}\b", body):
                opts[flag] = 1
                body = re.sub(rf"\b{flag}\b", "", body)
        tt, sel = compile_lut(body.strip())
        img.luts[k] = Lut(body.strip(), tt, sel, opts.get("registered", 0), opts.get("tick", 0),
                          int("pin" in opts), opts.get("pin", 0))
    else:
        raise AsmError(f"unknown directive {d}")


def assemble(text: str, defines: dict[str, int] | None = None) -> Image:
    img = Image()
    img.defines.update(defines or {})
    img.cmdline_defines = set(defines or {})
    lines = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.split(r"[;#]|//", raw, maxsplit=1)[0].strip()
        if line:
            lines.append((n, line))
    # pass 1: labels
    pc = 0
    for n, line in lines:
        while (m := re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)):
            img.labels[m.group(1)] = pc
            line = m.group(2)
        if line and not line.startswith("."):
            pc += 1
    # pass 2
    pc = 0
    for n, line in lines:
        try:
            line = re.sub(r"^([A-Za-z_]\w*:\s*)+", "", line)
            if not line:
                continue
            if line.startswith("."):
                _directive(line, img, pc)
                continue
            body, side, delay = _split_mods(line, img)
            mn, _, argtext = body.partition(" ")
            args = [a for a in argtext.split(",")] if argtext.strip() else []
            word = _encode(mn.lower(), args, img, pc)
            dbits = 5 - img.side_count
            if delay >= (1 << dbits):
                raise AsmError(f"delay {delay} too big (max {(1 << dbits) - 1} with {img.side_count} side-set bits)")
            if side is not None and img.side_count == 0:
                raise AsmError("side value given but .side_set is 0")
            sv = (side or 0) & ((1 << img.side_count) - 1)
            word |= ((sv << dbits) | delay) << 8
            img.words.append(word)
            img.listing.append(f"{pc:2d}: {word:04x}  {line}")
            pc += 1
        except AsmError as e:
            raise AsmError(f"line {n}: {e}") from None
    if len(img.words) > isa.IMEM_DEPTH:
        raise AsmError(f"program is {len(img.words)} instructions; the engine holds {isa.IMEM_DEPTH}")
    return img


def assemble_file(path: str | Path, defines: dict[str, int] | None = None) -> Image:
    return assemble(Path(path).read_text(), defines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source")
    ap.add_argument("-o", "--output", help="write JSON image here")
    ap.add_argument("-D", action="append", default=[], help="NAME=VALUE define")
    a = ap.parse_args()
    defs = {k: int(v, 0) for k, v in (d.split("=", 1) for d in a.D)}
    try:
        img = assemble_file(a.source, defs)
    except AsmError as e:
        sys.exit(f"{a.source}: {e}")
    print(f"; {img.name}: {len(img.words)} instructions")
    print("\n".join(img.listing))
    if a.output:
        Path(a.output).write_text(json.dumps(img.to_json(), indent=1))


if __name__ == "__main__":
    main()
