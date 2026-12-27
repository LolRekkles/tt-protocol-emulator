"""Build one Verilog module with Icarus and run its cocotb tests (one call per pytest test)."""

import os
from pathlib import Path

from cocotb_tools.runner import get_runner

UNIT_DIR = Path(__file__).resolve().parent
TEST_DIR = UNIT_DIR.parent
SRC_DIR = TEST_DIR.parent / "src"
TOOLS_DIR = TEST_DIR.parent / "tools"


def run_unit(
    toplevel: str,
    sources: list[str],
    tb_module: str,
    parameters: dict | None = None,
    tag: str = "",
    testcase: str | None = None,
    extra_env: dict | None = None,
) -> None:
    """Build `sources` (relative to src/, or absolute) with `toplevel` and run cocotb module `tb_module`.

    Each parameter set gets its own build dir (`tag` distinguishes them). Waves go to
    sim_build/<toplevel><tag>/ so they can be opened in Surfer. Failing cocotb tests raise,
    so the calling pytest test fails.
    """
    paths = [Path(s) if Path(s).is_absolute() else SRC_DIR / s for s in sources]
    build_dir = UNIT_DIR / "sim_build" / f"{toplevel}{tag}"
    runner = get_runner(os.getenv("SIM", "icarus"))
    runner.build(
        sources=paths,
        hdl_toplevel=toplevel,
        parameters=parameters or {},
        build_dir=build_dir,
        timescale=("1ns", "1ps"),
        waves=True,
        always=True,
    )
    runner.test(
        hdl_toplevel=toplevel,
        test_module=tb_module,
        testcase=testcase,
        parameters=parameters or {},
        build_dir=build_dir,
        test_dir=build_dir,
        waves=True,
        extra_env={
            "PYTHONPATH": os.pathsep.join([str(UNIT_DIR), str(TEST_DIR), str(TOOLS_DIR), os.environ.get("PYTHONPATH", "")]),
            **(extra_env or {}),
        },
    )
