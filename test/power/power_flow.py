#!/usr/bin/env python3
"""Energy measurement: the clock-gated design against the same design without clock gating.

    test/power/power.sh [--layout RUN_DIR] [--jobs N] [scenario ...]

For each design the flow
  1. synthesises the 3-engine chip with yosys to IHP sg13cmos5l cells,
  2. runs the gate-level netlist through each scenario in tb_power.py (Icarus +
     the PDK's cell models), dumping a VCD of only the measured window,
  3. asks OpenSTA for average power from that VCD (typical corner, 1.2 V, 25 C,
     33.3 MHz: the clock the layout is checked at).

Every (design, scenario) pair runs on its own, N at a time.

Designs (see DESIGNS): ungated (no clock gates, flip-flop memories; sleep-on-WAIT
already present), icg_scm (round 1: engine clock gates, latch memories, FIFO entry
gates) and gated (the working tree). With --layout, also the hardened netlist with
its extracted parasitics.

Results go to test/power/results.json and results.md. Run inside the LibreLane
nix shell (power.sh does that) so yosys, iverilog and sta are on PATH.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from cocotb_tools.runner import get_results, get_runner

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
NE = 3           # engines in every design (older commits default to 4)
FILES = ["project.v", "pe_spi_target.v", "pe_host.v", "pe_engine.v", "pe_fifo.v", "pe_lut8.v",
         "pe_icg.v", "pe_scm.v"]
# design -> {file: commit} (None = working tree); files absent from a design are left out
DESIGNS = {
    # no clock gating: engine/FIFO/LUT from before gating, top level + host from 8da620e
    # (same as 2cbbb83 except loop-variable names that yosys mis-read as latches)
    "ungated": {"project.v": "8da620e", "pe_spi_target.v": "8da620e", "pe_host.v": "8da620e",
                "pe_engine.v": "2cbbb83", "pe_fifo.v": "2cbbb83", "pe_lut8.v": "2cbbb83"},
    # round 1: per-engine ICG, latch SCM imem + LUT tables, per-entry FIFO ICGs
    "icg_scm": {f: "8da620e" for f in FILES},
    # final: round 2 also gates LUT state, LUT control (SCM), FIFO pointers, divider,
    # host decoder and global registers
    "gated": {f: None for f in FILES},
}
SCENARIOS = ["idle", "uart_rx_idle", "uart_rx", "uart_tx", "three"]
CLK_NS = 30


def sh(cmd, **kw):
    subprocess.run(cmd, check=True, **kw)


def prepare(design: str) -> Path:
    src = BUILD / design / "src"
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    for f, commit in DESIGNS[design].items():
        if commit is None:
            shutil.copy(REPO / "src" / f, src / f)
        else:
            text = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:src/{f}"],
                                  check=True, capture_output=True, text=True).stdout
            (src / f).write_text(text)
    return src


def synth(design: str) -> Path:
    src = prepare(design)
    out = BUILD / design / "netlist.v"
    files = " ".join(str(p) for p in sorted(src.glob("*.v")))
    ys = BUILD / design / "synth.ys"
    ys.write_text(f"""read_liberty -lib {LIB}
read_verilog -sv {files}
chparam -set NE {NE} {TOP}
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


def build(design: str, netlist: Path) -> None:
    vcd_runner().build(sources=[*CELLS, netlist, HERE / "pwr_tb.v"], hdl_toplevel="pwr_tb",
                       build_dir=BUILD / design / "sim", timescale=("1ns", "1ps"), defines={"FUNCTIONAL": 1},
                       always=True)


def simulate(design: str, scenario: str) -> dict:
    bdir = BUILD / design / "sim"
    tdir = bdir / scenario
    tdir.mkdir(parents=True, exist_ok=True)
    vcd, mfile = tdir / f"{scenario}.vcd", tdir / "meta.json"
    for p in (vcd, mfile):
        p.unlink(missing_ok=True)
    results = vcd_runner().test(hdl_toplevel="pwr_tb", hdl_toplevel_lang="verilog", test_module="tb_power",
                                build_dir=bdir, test_dir=tdir, plusargs=[f"+vcd={vcd}"],
                                extra_env={"POWER_SCENARIO": scenario, "POWER_META": str(mfile),
                                           "POWER_CLK_NS": str(CLK_NS)})
    ran, failed = get_results(results)
    assert ran == 1 and failed == 0, f"{design}/{scenario}: the netlist did not do its job"
    return json.loads(mfile.read_text()) | {"vcd": str(vcd)}


def measure(design: str, netlist: Path, spef: Path | None, scenario: str) -> dict:
    m = simulate(design, scenario)
    p = power(netlist, m["vcd"], spef)
    Path(m["vcd"]).unlink()                      # hundreds of MB; the power report stays
    t = m["clks"] * CLK_NS * 1e-9
    r = {"power_W": p, "window_s": t, "bytes": m["bytes"]}
    if m["bytes"]:
        r["energy_per_byte_J"] = p["total"] * t / m["bytes"]
    print(f"{design}/{scenario}: {p['total'] * 1e6:.0f} uW", flush=True)
    return r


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
    ap.add_argument("--jobs", type=int, default=4, help="simulations at a time (about 0.5 GB of memory each)")
    ap.add_argument("scenarios", nargs="*", default=SCENARIOS)
    args = ap.parse_args()

    with ProcessPoolExecutor(args.jobs) as pool:
        designs = {d: (nl, None) for d, nl in zip(DESIGNS, pool.map(synth, DESIGNS))}
        if args.layout:
            designs["layout"] = (next((args.layout / "final/nl").glob("*.nl.v")).resolve(),
                                 next((args.layout / "final/spef/nom").glob("*.spef")).resolve())
        list(pool.map(build, designs, [nl for nl, _ in designs.values()]))
        jobs = {(d, s): pool.submit(measure, d, nl, spef, s) for d, (nl, spef) in designs.items() for s in args.scenarios}
        results = {d: {"area_um2": area(d) if d in DESIGNS else None,
                       "scenarios": {s: jobs[d, s].result() for s in args.scenarios}} for d in designs}
    (HERE / "results.json").write_text(json.dumps(results, indent=2))
    write_md(results)


def write_md(results: dict):
    ds = list(results)
    last = ds[-1]                                # the layout if it was measured, else the gated netlist
    rows = ["| Scenario | " + " | ".join(f"{d} (µW)" for d in ds) + f" | {last} vs ungated | energy / byte ({last}) |",
            "|---|" + "---|" * len(ds) + "---|---|"]
    for s in results[last]["scenarios"]:
        pw = {d: results[d]["scenarios"][s]["power_W"]["total"] * 1e6 for d in ds}
        e = results[last]["scenarios"][s].get("energy_per_byte_J")
        rows.append(f"| {s} | " + " | ".join(f"{pw[d]:.0f}" for d in ds)
                    + f" | {100 * (1 - pw[last] / pw['ungated']):.0f}% lower | "
                    + (f"{e * 1e9:.0f} nJ" if e else "—") + " |")
    rows += ["", "| Design | Synthesised cell area (µm²) |", "|---|---|"]
    for d in ds:
        if results[d]["area_um2"]:
            rows.append(f"| {d} | {results[d]['area_um2']:,.0f} |")
    (HERE / "results.md").write_text("\n".join(rows) + "\n")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
