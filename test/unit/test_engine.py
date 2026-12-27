from runner import run_unit

ENGINE_SRC = ["pe_engine.v", "pe_fifo.v", "pe_lut8.v"]


def test_engine_random_vs_model():
    run_unit("pe_engine", ENGINE_SRC, "tb_engine_diff", tag="_diff")
