import os

from runner import run_unit

ENGINE_SRC = ["pe_engine.v", "pe_fifo.v", "pe_lut8.v", "pe_icg.v", "pe_scm.v"]


def test_engine_random_vs_model():
    # DIFF_TAG gives parallel runs (different DIFF_SEEDs) their own build directories
    run_unit("pe_engine", ENGINE_SRC, "tb_engine_diff", tag="_diff" + os.environ.get("DIFF_TAG", ""))
