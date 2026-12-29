from pathlib import Path

from runner import run_unit

HERE = Path(__file__).resolve().parent


def test_smoke_dff():
    run_unit("smoke_dff", [str(HERE / "smoke_dff.v")], "tb_smoke")
