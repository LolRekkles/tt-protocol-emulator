| Scenario | ungated (µW) | icg_scm (µW) | gated (µW) | gated vs ungated | energy / byte (gated) |
|---|---|---|---|---|---|
| idle | 8566 | 1259 | 302 | 96% lower | — |
| uart_rx_idle | 8496 | 1245 | 300 | 96% lower | — |
| uart_rx | 8480 | 1264 | 362 | 96% lower | 31.3 nJ (ungated 732.7 nJ) |
| uart_tx | 8490 | 1241 | 354 | 96% lower | 30.8 nJ (ungated 736.9 nJ) |

| Design | Synthesised cell area (µm²) |
|---|---|
| ungated | 357,812 |
| icg_scm | 288,894 |
| gated | 284,897 |
