# Transfer of schedule faults across buildings and weather

We fixed two additional EnergyPlus inputs and two weather files after inspecting their object schemas and before simulating the four cells. Both buildings were outside the ten-building development cohort. Each building contributes paired weather observations, giving two independent building families. All four planned cells remain in the denominator. This exercise measures whether the prescribed changes produce detectable physical errors under the development protocol.

| Building input at the pinned revision | Zone and intervention | Evaluation month |
|---|---|---|
| `RefBldgHospitalNew2004_Chicago.idf` | Assign `Kitchen_CLGSETP_SCH` to the cooling field of `OR1_Flr_2 DualSPSched` in zone `OR1_Flr_2`. | July |
| `5ZoneSwimmingPool.idf` | Assign `Htg-SetP-Sch` to the heating field of `DualSetPointPool` in `SPACE1-1`. This thermostat is the third control slot for the zone. | January |

Both interventions use existing temperature schedules. The Chicago O'Hare and Phoenix Sky Harbor TMY3 files change run-period weather, with the same original design-day sizing inputs in both runs. The manifest is deterministic and uses no random seed. Input and weather blob digests are pinned in [the runner](transfer.py). The simulation cache keys include both model parameters and weather content.

The original and damaged models run for days 8–14 and 22–28. An intervention qualifies for repair scoring only if the damaged building exceeds either 1% normalized electricity-demand RMSE or 0.2 °C zone-temperature RMSE on **both** weeks. In an unobservable cell, the available measurements cannot distinguish the damaged model from an acceptable one under these criteria. Method fields for such cells are left empty. The code does not select replacement interventions.

| Building | Weather | Damaged open/hidden zone RMSE (°C) | Qualified for repair | Two-proposal search |
|---|---|---:|---|---|
| Hospital | Chicago | 0.055 / 0.049 | No | Unscored |
| Hospital | Phoenix | 0.035 / 0.006 | No | Unscored |
| Swimming pool | Chicago | 0.420 / 0.463 | Yes | Failed |
| Swimming pool | Phoenix | 0.063 / 0.175 | No | Unscored |

One of four planned cells qualified. In that cell the inverse edit recovered both reference traces and two-proposal search failed. In each of the other three cells the damaged model met both thresholds in both weeks. These results expose a limitation in expanding the benchmark by injecting a valid reference substitution: the simulation must first establish that the resulting error is observable. A subsequent study should retain this denominator and report both observability and repair conditional on observability. Model calls on these transfer cases are pending. [Measured controls, full precision](transfer-controls.csv)

Run `python transfer.py controls --energyplus PATH_TO_EXECUTABLE` to reproduce the four cells with EnergyPlus 22.1.0. The default outputs are `runs/transfer/controls/results.json` and `runs/transfer/controls/results.csv`. An optional `--jobs 4` evaluates the weather cells in parallel. For a separately authorized model evaluation, `python transfer.py kimi --energyplus PATH_TO_EXECUTABLE --budget-usd 10` uses the development runner's three prompt arms and completion ledger in `runs/transfer/kimi/`. This run has its own spending cap. Only observable cells are sent to the model.
