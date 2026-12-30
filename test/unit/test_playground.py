"""The playground's JavaScript against the Python assembler and engine model.

The model is compared with the RTL on every clock (test_engine.py), so agreeing
with the model means the browser shows what the chip does. Needs Node.js."""

import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(Path(__file__).resolve().parent)]

import pe_isa as isa  # noqa: E402
from pasm import assemble  # noqa: E402
from pe_model import EngineModel  # noqa: E402

NODE = shutil.which("node")
if NODE is None and not os.environ.get("CI"):
    pytest.skip("Node.js is not installed", allow_module_level=True)

FIELDS = ["pc", "x", "y", "isr", "osr", "isr_cnt", "osr_cnt", "dly", "pout", "poe", "tmo_flag", "sleeping",
          "tmo_sticky", "tx_level", "rx_level"]


def node(script: str, data) -> object:
    js = f"const PE = require({json.dumps(str(ROOT / 'playground' / 'engine.js'))});\n" \
         f"const input = JSON.parse(require('fs').readFileSync(0));\n{script}"
    r = subprocess.run([NODE, "-e", js], input=json.dumps(data), capture_output=True, text=True, timeout=100)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_assembler_matches():
    sources = [(p.read_text(), d) for p in sorted((ROOT / "programs").glob("*.pasm"))
               for d in ({}, {"CLKDIV": 7})]
    sources.append((".define A 3\n.define B (A << 2) + 1\n.lut 3 = !(in0 ^ l2) & 1 | side0 registered pin P4\n"
                    "a: set x, B - A*2 % 5 [A ^ 1]\n jmp x--, a\n mov isr, ::osr\n mov y, x+1", {}))
    got = node("console.log(JSON.stringify(input.map(([t, d]) => PE.pasm.writes(PE.pasm.assemble(t, d)))))", sources)
    for (text, d), w in zip(sources, got):
        assert w == [list(t) for t in assemble(text, d).writes()], text[:200]


def test_assembler_errors_name_the_line():
    bad = ["nop\n  jmp nowhere", "set x, 40", "nop\nnop\nwait 1 lut", ".lut 0 = in0 & in7", "nop\n" * 33]
    got = node("""console.log(JSON.stringify(input.map((t) => {
        try { PE.pasm.assemble(t); return null; } catch (e) { return [e instanceof PE.pasm.AsmError, e.line]; } })))""", bad)
    assert got == [[True, 2], [True, 1], [True, 3], [True, 1], [True, 33]]


def test_engine_matches_model():
    from tb_engine_diff import rand_config, rand_instr   # the generator the RTL test uses

    rng = random.Random(int(os.environ.get("DIFF_SEED", "1")))
    cases, expect = [], []
    for _ in range(int(os.environ.get("PLAYGROUND_CASES", "150"))):
        m = EngineModel()
        writes = [(isa.E_IMEM + a, rand_instr(rng)) for a in range(32)] + rand_config(rng)
        steps, states = [], []
        pins, ev = rng.getrandbits(20), 0
        for t in range(300):
            if rng.random() < 0.3:
                pins ^= 1 << rng.randrange(20)
            if rng.random() < 0.05:
                ev ^= 1 << rng.randrange(8)
            r = rng.random()
            write = [isa.E_TXFIFO, rng.getrandbits(32)] if r < 0.08 else [isa.E_X, rng.getrandbits(32)] if r < 0.09 else None
            steps.append([pins, ev, int(rng.random() > 0.02), int(t == 0 or rng.random() < 0.003), write, 0.1 < r < 0.15])
        for off, v in writes:
            m.host_write(off, v)
            m.clock(run=0)
        for pins, ev, run, restart, write, pop in steps:
            if write:
                m.host_write(*write)
            popped = m.host_pop() if pop else 0
            out = m.pin_out(pins)
            m.clock(pins, ev, run, restart)
            s = m.state()
            states.append([out, popped] + [s[f] for f in FIELDS] + [m.ev_set, m.ev_clr])
        cases.append([writes, steps])
        expect.append(states)
    got = node("""console.log(JSON.stringify(input.map(([writes, steps]) => {
        const e = new PE.Engine();
        for (const [o, v] of writes) { e.write(o, v); e.clock(0, 0, 0, 0); }
        return steps.map(([pins, ev, run, restart, write, pop]) => {
            if (write) e.write(...write);
            const popped = pop ? e.pop() : 0, out = e.pinOut(pins);
            e.clock(pins, ev, run, restart);
            return [out, popped, ...e.state()];
        });
    })))""", cases)
    for i, (g, e) in enumerate(zip(got, expect)):
        for t, (a, b) in enumerate(zip(g, e)):
            assert a == b, f"case {i} clock {t}: js {dict(zip(['out', 'pop'] + FIELDS, a))} model {dict(zip(['out', 'pop'] + FIELDS, b))}"


def test_programs_are_up_to_date():
    from build_playground import programs_js
    assert (ROOT / "playground" / "programs.js").read_text() == programs_js(), "run tools/build_playground.py"


def test_demos():
    """Every demo runs to the end, and reading its pins back gives what was put in."""
    got = node("""
        Object.assign(PE, require(input.dir + "/demos.js"), require(input.dir + "/programs.js"));
        PE.programs.square_wave = PE.SQUARE;
        const out = {};
        for (const d of PE.demos) {
            const tr = PE.simulate(d, d.programs.map((p) => PE.programs[p]), input.values[d.id]);
            out[d.id] = [tr.finished, tr.result, tr.rows.map((r) => r.spans.map((s) => s.text))];
        }
        console.log(JSON.stringify(out));""",
               {"dir": str(ROOT / "playground"),
                "values": {"usb": "Q", "i2c": "Zq", "uart": "caf\u00e9", "spi": "abc", "ws2812": "#010203 #ff0080"}})
    assert got["usb"] == [True, "The keyboard sent \u201cQ\u201d, and the engine acknowledged it.",
                          [["IN, address 5", "DATA0 02 00 14 00 00 00 00 00", "ACK"]]]
    assert got["i2c"][:2] == [True, "Read back from address 0x50: Z q"]
    assert got["i2c"][2][0][-5:] == ["start", "read 0x50 ack", "0x5a ack", "0x71 nack", "stop"]
    assert got["uart"][:2] == [True, "Engine 1 received \u201ccaf\u00e9\u201d."]
    assert got["spi"][:2] == [True, "Sent \u201cabc\u201d and got \u201cABC\u201d back."]
    assert got["ws2812"] == [True, "2 lights lit.", [["#010203", "#ff0080"]]]
