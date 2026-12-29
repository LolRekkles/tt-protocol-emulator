import os

from runner import run_unit

CHIP_SRC = ["project.v", "pe_spi_target.v", "pe_host.v", "pe_fifo.v", "pe_lut8.v", "pe_engine.v", "pe_icg.v", "pe_scm.v"]


def test_chip_programs():
    # CHIP_TEST=<name> runs one test, in its own build directory (safe to run in parallel)
    one = os.environ.get("CHIP_TEST") or None
    run_unit("tt_um_lolrekkles_protoemu", CHIP_SRC, "tb_chip", tag=f"_chip_{one}" if one else "_chip", testcase=one)
