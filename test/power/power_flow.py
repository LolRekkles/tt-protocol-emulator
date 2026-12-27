#!/usr/bin/env python3
"""A/B energy measurement: clock-gated design vs the same design without clock gating.

    ~/ttsetup/power.sh [--layout RUN_DIR] [scenario ...]

For each design the flow
  1. synthesises the chip with yosys to IHP sg13cmos5l cells,
  2. runs the gate-level netlist through each scenario in tb_power.py (Icarus +
     the PDK's cell models), dumping a VCD of only the measured window,
  3. asks OpenSTA for average power from that VCD (typical corner, 1.2 V, 25 C).

Designs:
  ungated  engine/FIFO/LUT RTL from commit 2cbbb83 (flip-flop memories, enable muxes,
           no clock gates; sleep-on-WAIT already present), current top level
  gated    current RTL (per-engine ICG, latch SCM imem + LUT tables, per-entry FIFO ICGs)
  layout   (with --layout) the hardened gated netlist with its extracted parasitics

Results go to test/power/results.json and results.md. Run inside the LibreLane
nix shell (power.sh does that) so yosys, iverilog and sta are on PATH.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import sys

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
# the cocotb runner hands the simulator this process's sys.path as PYTHONPATH
sys.path[:0] = [str(HERE), str(REPO / "test"), str(REPO / "tools")]
BUILD = HERE / "build"
PDK = Path(os.environ.get("PDK_ROOT", Path.home() / "ttsetup/pdk")) / "ihp-sg13cmos5l"
LIB = PDK / "libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib"
CELLS = [PDK / "libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v"]
CELLS += [p for p in [PDK / "libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_udp.v"] if p.exists()]
TOP = "tt_um_lolrekkles_protoemu"
BASE_COMMIT = "2cbbb83"
CHIP = ["project.v", "pe_spi_target.v", "pe_host.v"]
CORE = ["pe_engine.v", "pe_fifo.v", "pe_lut8.v"]
SCENARIOS = ["idle", "uart_rx_idle", "uart_rx", "uart_tx"]
CLK_NS = 20.0


def sh(cmd, **kw):
    subprocess.run(cmd, check=True, **kw)


def prepare(design: str) -> Path:
    src = BUILD / design / "src"
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    for f in CHIP:
        shutil.copy(REPO / "src" / f, src / f)
    if design == "ungated":
        for f in CORE:
            text = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE_COMMIT}:src/{f}"],
                                  check=True, capture_output=True, text=True).stdout
            (src / f).write_text(text)
        return src
    for f in CORE + ["pe_icg.v", "pe_scm.v"]:
        shutil.copy(REPO / "src" / f, src / f)
    return src


def synth(design: str) -> Path:
    src = prepare(design)
    out = BUILD / design / "netlist.v"
    files = " ".join(str(p) for p in sorted(src.glob("*.v")))
    ys = BUILD / design / "synth.ys"
    ys.write_text(f"""read_liberty -lib {LIB}
read_verilog -sv {files}
synth -top {TOP} -flatten
dfflibmap -liberty {LIB}
abc -liberty {LIB}
opt_clean -purge
setundef -zero
splitnets
opt_clean
stat -liberty {LIB}
write_verilog -noattr -noexpr {out}
""")
    sh(["yosys", "-q", "-l", str(BUILD / design / "synth.log"), str(ys)])
    return out


def area(design: str) -> float:
    log = (BUILD / design / "synth.log").read_text()
    return float(re.findall(r"Chip area for module '\\" + TOP + r"': ([\d.]+)", log)[-1])


def vcd_runner():
    """Icarus runner whose vvp writes VCD (OpenSTA reads VCD; the stock runner asks for -none or -fst)."""
    base = type(get_runner("icarus"))

    class VcdIcarus(base):
        def _test_command(self):
            return [[("-vcd" if a == "-none" else a) for a in cmd] for cmd in super()._test_command()]
    return VcdIcarus()


def simulate(design: str, netlist: Path, scenarios: list[str]) -> dict:
    runner = vcd_runner()
    bdir = BUILD / design / "sim"
    runner.build(sources=[*CELLS, netlist, HERE / "pwr_tb.v"], hdl_toplevel="pwr_tb",
                 build_dir=bdir, timescale=("1ns", "1ps"), defines={"FUNCTIONAL": 1},
                 always=True)
    meta = {}
    for s in scenarios:
        vcd, mfile = bdir / f"{s}.vcd", bdir / f"{s}.json"
        for p in (vcd, mfile):
            p.unlink(missing_ok=True)
        runner.test(hdl_toplevel="pwr_tb", test_module="tb_power", build_dir=bdir,
                    test_dir=bdir, plusargs=[f"+vcd={vcd}"],
                    extra_env={"POWER_SCENARIO": s, "POWER_META": str(mfile)})
        meta[s] = json.loads(mfile.read_text()) | {"vcd": str(vcd)}
    return meta


def power(netlist: Path, vcd: str, spef: Path | None = None) -> dict:
    tcl = Path(vcd).with_suffix(".sta.tcl")
    tcl.write_text(f"""read_liberty {LIB}
read_verilog {netlist}
link_design {TOP}
create_clock -name clk -period {CLK_NS} [get_ports clk]
set_input_transition 0.2 [all_inputs]
set_load 0.005 [all_outputs]
{f"read_spef {spef}" if spef else ""}
read_vcd -scope pwr_tb/dut {vcd}
report_activity_annotation
report_power -digits 6
""")
    out = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", str(tcl)],
                         check=True, capture_output=True, text=True).stdout
    Path(vcd).with_suffix(".power.txt").write_text(out)
    groups = {}
    for line in out.splitlines():
        m = re.match(r"^(Sequential|Combinational|Clock|Macro|Pad|Total)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)", line)
        if m:
            groups[m.group(1).lower()] = float(m.group(5))
    return groups


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", type=Path, help="hardened run dir (runs/wokwi) of the gated design")
    ap.add_argument("scenarios", nargs="*", default=SCENARIOS)
    args = ap.parse_args()

    results = {}
    designs = [("ungated", None, None), ("gated", None, None)]
    if args.layout:
        nl = next((args.layout / "final/nl").glob("*.nl.v"))
        spef = next((args.layout / "final/spef/nom").glob("*.spef"), None)
        designs.append(("layout", nl, spef))
    for design, nl, spef in designs:
        if nl is None:
            nl = synth(design)
        meta = simulate(design, nl, args.scenarios)
        results[design] = {"area_um2": area(design) if design != "layout" else None, "scenarios": {}}
        for s, m in meta.items():
            p = power(nl, m["vcd"], spef)
            t = m["clks"] * CLK_NS * 1e-9
            r = {"power_W": p, "window_s": t, "bytes": m["bytes"]}
            if m["bytes"]:
                r["energy_per_byte_J"] = p["total"] * t / m["bytes"]
            results[design]["scenarios"][s] = r
    (HERE / "results.json").write_text(json.dumps(results, indent=2))
    write_md(results)


def write_md(results: dict):
    rows = ["| Scenario | " + " | ".join(f"{d} power (µW)" for d in results) + " | saving | energy / byte (gated) |",
            "|---|" + "---|" * len(results) + "---|---|"]
    for s in results["gated"]["scenarios"]:
        pw = [results[d]["scenarios"][s]["power_W"]["total"] * 1e6 for d in results]
        u, g = pw[0], pw[1]
        e = results["gated"]["scenarios"][s].get("energy_per_byte_J")
        rows.append(f"| {s} | " + " | ".join(f"{v:.1f}" for v in pw)
                    + f" | {100 * (1 - g / u):.0f}% | " + (f"{e * 1e9:.2f} nJ" if e else "—") + " |")
    a = [results[d]["area_um2"] for d in ("ungated", "gated")]
    rows += ["", f"Synthesised cell area: ungated {a[0]:,.0f} µm², gated {a[1]:,.0f} µm² "
             f"({100 * (1 - a[1] / a[0]):.0f}% smaller)."]
    (HERE / "results.md").write_text("\n".join(rows) + "\n")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
