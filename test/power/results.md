| Scenario | ungated (µW) | icg_scm (µW) | gated (µW) | gated vs ungated | energy / byte (gated) |
|---|---|---|---|---|---|
| idle | 12544 | 1583 | 353 | 97% lower | — |
| uart_rx_idle | 12474 | 1569 | 351 | 97% lower | — |
| uart_rx | 12458 | 1587 | 413 | 97% lower | 35.7 nJ (ungated 1076.4 nJ) |
| uart_tx | 12468 | 1563 | 405 | 97% lower | 35.2 nJ (ungated 1082.2 nJ) |

| Design | Synthesised cell area (µm²) |
|---|---|
| ungated | 527,774 |
| icg_scm | 418,022 |
| gated | 419,673 |
