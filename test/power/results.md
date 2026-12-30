| Scenario | ungated (µW) | icg_scm (µW) | gated (µW) | layout (µW) | layout vs ungated | energy / byte (layout) |
|---|---|---|---|---|---|---|
| idle | 8364 | 1057 | 237 | 978 | 88% lower | — |
| uart_rx_idle | 8319 | 1047 | 236 | 977 | 88% lower | — |
| uart_rx | 8308 | 1064 | 280 | 1058 | 87% lower | 91 nJ |
| uart_tx | 8316 | 1047 | 275 | 1057 | 87% lower | 92 nJ |
| three | 8165 | 1283 | 582 | 1556 | 81% lower | — |

| Design | Synthesised cell area (µm²) |
|---|---|
| ungated | 527,774 |
| icg_scm | 418,022 |
| gated | 419,673 |
