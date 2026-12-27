| Scenario | ungated (µW) | icg_scm (µW) | gated (µW) | gated vs ungated | energy / byte (gated) |
|---|---|---|---|---|---|
| idle | 16522 | 1907 | 404 | 98% lower | — |
| uart_rx_idle | 16451 | 1892 | 402 | 98% lower | — |
| uart_rx | 16436 | 1912 | 464 | 97% lower | 40.1 nJ (ungated 1420.1 nJ) |
| uart_tx | 16445 | 1888 | 455 | 97% lower | 39.5 nJ (ungated 1427.4 nJ) |

| Design | Synthesised cell area (µm²) |
|---|---|
| ungated | 697,248 |
| icg_scm | 557,868 |
| gated | 548,327 |
