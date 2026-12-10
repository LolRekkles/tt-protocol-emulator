from runner import run_unit


def test_uart_tx_fast():
    run_unit("uart_tx", ["uart_tx.v"], "tb_uart_tx", {"CLKS_PER_BIT": 8}, tag="_cpb8")


def test_uart_tx_115200():
    run_unit(
        "uart_tx", ["uart_tx.v"], "tb_uart_tx", {"CLKS_PER_BIT": 434}, tag="_cpb434", testcase="sends_bytes"
    )
