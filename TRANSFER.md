# Transfer of schedule faults across buildings and weather

We fixed two additional EnergyPlus inputs and two weather files after inspecting their object schemas and before simulating the four cells. Both buildings lie outside the ten-building development cohort. Each building contributes paired weather observations, giving two independent building families. All four planned cells remain in the denominator.

| Building input at the pinned revision | Zone and intervention | Evaluation month |
|---|---|---|
| `RefBldgHospitalNew2004_Chicago.idf` | Assign `Kitchen_CLGSETP_SCH` to the cooling field of `OR1_Flr_2 DualSPSched` in zone `OR1_Flr_2`. | July |
| `5ZoneSwimmingPool.idf` | Assign `Htg-SetP-Sch` to the heating field of `DualSetPointPool` in `SPACE1-1`. This thermostat is the third control slot for the zone. | January |

Both interventions use existing temperature schedules. The Chicago O'Hare and Phoenix Sky Harbor TMY3 files change run-period weather while holding design-day sizing inputs fixed. Input and weather blob digests are pinned in [transfer.py](transfer.py).

The original and damaged models run for days 8–14 and 22–28. An intervention qualifies for repair scoring only if the damaged building exceeds either 1% normalized electricity-demand RMSE or 0.2 °C zone-temperature RMSE on **both** weeks. Method fields for unobservable cells remain unscored.

| Building | Weather | Damaged open/hidden RMSE (°C) | Qualified | 1-shot graph | 2-prop. search | Kimi `bm25` | Kimi `graph_ctx` | Kimi `full` |
|---|---|---:|:---:|:---:|:---:|:---:|:---:|:---:|
| Hospital | Chicago | 0.055 / 0.049 | No | Unscored | Unscored | — | — | — |
| Hospital | Phoenix | 0.035 / 0.006 | No | Unscored | Unscored | — | — | — |
| Swimming pool | Chicago | 0.420 / 0.463 | Yes | Failed | Failed | **Pass (1)** | **Pass (1)** | **Pass (1)** |
| Swimming pool | Phoenix | 0.063 / 0.175 | No | Unscored | Unscored | — | — | — |

One of four planned cells qualified (`1/4` observable denominator). On `SwimmingPool-Chicago`, the oracle patch recovered both traces, while both the no-op-free 1-shot `graph` heuristic and `two_proposal_search` failed. All three `kimi-k3.1-pro` arms (`bm25`, `graph_context`, `full`) recovered the exact repair (`0.0` NRMSE / `0.0 °C` RMSE) on the first proposal (`bm25`: 6,586 prompt / 213 completion / 169 reasoning tokens, `$0.0153`; `graph_context`: 1,634 prompt / 332 completion / 288 reasoning tokens, `$0.0066`; `full`: 31,263 prompt / 240 completion / 196 reasoning tokens, `$0.0649`; total `$0.0868`). Full per-call completion IDs and SHA-256 digests are recorded in [kimi-transfer-calls.csv](kimi-transfer-calls.csv). [Simulator controls CSV](transfer-controls.csv) · [Transfer pass/fail CSV](kimi-transfer-results.csv)

Reproduce controls with `python transfer.py controls --energyplus PATH_TO_EXECUTABLE` and live Kimi evaluations with `python transfer.py kimi --energyplus PATH_TO_EXECUTABLE --budget-usd 1.8`.
