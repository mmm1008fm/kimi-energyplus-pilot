# When Does Native Long-Context Reasoning Beat Compact Retrieval in Building Energy Fault Repair?

Can native long-context reasoning reduce simulator evaluations when repairing misassigned, anonymized, coupled, or unlisted/envelope faults in EnergyPlus? Across **92 evaluated live `kimi-k3.1-pro` calls across 6 published CSVs ($9.585 actual spend; 93 total SQLite ledger calls, $9.669 including 1 superseded Stage-2D Round-2 call)** spanning five EnergyPlus 22.1.0 cohorts, we empirically demonstrate all three regimes of the retrieval-vs-context Pareto frontier:

- **Stage 1 + Transfer (11 distinct observable cases: 10/10 Chicago DOE buildings + 1/4 observable `SwimmingPool-Chicago`, `$2.185`):** All three Kimi arms recovered **11/11 (100%)** vs **7/11** for 1-shot graph heuristics and **8/11** for classical two-proposal search (`graph_context` matched `full` at **26.5x** lower cost).
- **Stage 2A/2B (`hard_pilot.py`, 6 cases = 4 `anonymized_known_zone` + 2 `unknown_zone_multi_utility`, `$2.213`):** With SHA-256 anonymized schedules (`TEMP_SCH_01..NN`), weekday/weekend `Electricity + NaturalGas` diagnostics, and multi-turn history, all three Kimi arms scored **6/6 (100%)**, while Round-2 prefix caching reached **96.75%–96.93%** on `FullServiceRestaurant`.
- **Stage 2C Coupled 2-Fault Plant/Loop Pilot (`coupled_pilot.py`, 4 large 19–55-zone models up to 872k chars, `$3.271`):** When two `SetpointManager:Scheduled` objects sharing a unique plant loop (`0` peers) are corrupted without hints, **`classical_search_r3` scored `0/4`**, **fair `classical_search_v2` (2-edit + orphan-first, `stage2c-fair-controls.csv`) scored `0/4` at matched 3 proposals (`pass@3`) and required 5–7 proposals (`24` total) to recover `4/4`**, and **24k `bm25` failed `2/4 (50%)`** while burning `64,279` output (`63,741` reasoning) tokens (`$0.762`, hitting the 12k limit on `PrimarySchool`). By contrast, **`hierarchical_summary` (`4/4`, `$0.125`)**, **`nogeom_hvac` (`4/4`, `$0.949`)**, and **`full` (`4/4`, `$1.435`)** recovered `4/4` on Round 1 (`6.1x` cheaper than failing `bm25`), and offline all-conditioned-zone verification (`stage2c-fair-controls.csv`) confirmed `max_zone_rmse_c = 0.0 °C` across every Stage-2C winner (vs `2.10–12.01 °C` damaged).
- **Stage 2D Unlisted-HVAC & Geometry/Envelope 3-Tier Crossover (`crossover_pilot.py`, 3 fully pseudonymized 18–19-zone cases, 1-shot matched budget, `$1.482`):** With `Building`, `Schedule:Compact`, `Construction`, and `Material` names SHA-256 pseudonymized (`BLDG_XX`, `SCH_XX`, `CONSTR_XX`, `MAT_XX`) and strict all-conditioned-zone thermal gating (`max_zone_rmse_c <= 0.2 °C`; 3 of 4 defined `CROSSOVER_CASES` run live within the self-funded `$10` pilot balance, with `D4_LargeOffice_Roof` retained as an offline-verified M2 template), **`classical_search_r1` scored `0/3`** (requires 7, 2, 2 proposals to solve), **`hierarchical_summary` collapsed to `0/3 (0%)`** while burning **`36,000` completion (`35,991` reasoning) tokens (`$0.386`, 12k truncation on all 3 calls)**, and **`bm25_50k` (`$0.164`) plus `nogeom_hvac` (`$0.443`) reached `2/3 (66.7%)`** (solving `D1` cooling coil & `D2` economizer, failing `D3` roof envelope). **`full` lossless context was the sole `3/3 (100%)` winner (`$0.488`)**, achieving `0.0 °C` `max_zone_rmse_c` using only **`4,312` completion (`4,171` reasoning) tokens (`8.6x` fewer reasoning tokens than `hierarchical_summary`)**.
- **Dual-Regime `reasoning_effort` Calibration (`effort_calibration.py`, `$0.435` unique):** On 7k `LargeOffice hierarchical_summary`, `low`/`high`/`max` passed at `120`/`289`/`1,711` reasoning tokens (`$0.016`/`$0.018`/`$0.032`). On 76.6k `D3_MediumOffice_Roof full`, all three efforts achieved `0.0 °C` `max_zone_rmse_c` using **`348` (`24.0s`, `$0.157`), `1,508` (`80.5s`, `$0.169`), and `5,891` (`269.3s`, `$0.212`) reasoning tokens** (`16.9x` spread).

## Experimental design

```mermaid
flowchart LR
  A[Pinned DOE model] --> B[Fault injection + SHA-256 pseudonymization]
  A --> V[Reference traces]
  B --> G[Classical search / BM25-50k / Hier. / NoGeom / Full]
  V --> D[Open-week weekday/weekend Elec+Gas]
  D --> G
  G --> P[JSON edit array 1-2 patches]
  P --> S[Open-week EnergyPlus simulation]
  S --> Q[Multi-turn prefix-cached feedback]
  P --> H[Held-out EnergyPlus days 22-28]
  Q --> H
  V --> H
```

All **16 DOE Commercial Reference Buildings** and **3 TMY3 climates** (`Chicago`, `Phoenix`, `Miami`) are pinned to EnergyPlus commit `ed759b17eef57ce5c55f8963e4b4e209f405158e` via Git blob SHA-1 digests (`DOE_MODELS_16`, `CLIMATES_3`). [Input collection](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles) · [Weather data](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/weather)

- **Verifier (`simulation.py`).** `score_multi` gates `Electricity:Facility` NRMSE <= 0.01, `NaturalGas:Facility` NRMSE <= 0.01 (or `gas_rmse_w <= 1e-6 W` when reference peak gas is zero), and conditioned-zone `max_zone_rmse_c <= 0.2 °C` (`traces_all_zones`).
- **Telemetry provenance note:** In `kimi-coupled-pilot-results.csv`, 5 replay calls (4 `LargeOffice` rows plus `PrimarySchool bm25_1`) have `new_completions=0` because they were cleanly replayed from `MeteredClient`'s SQLite ledger after a process timeout resume; in `kimi-effort-calibration.csv`, `D3_MediumOffice_Roof full high` reuses Stage-2D's completion (`source_note=reused_from_stage2d`) to avoid duplicate API billing, and `LargeOffice` `max_zone_rmse_c` (`0.0 °C`) is verified offline via cached `traces_all_zones`. Total SQLite ledger (`93` calls, `$9.6693`) includes 1 superseded `D1 hierarchical_summary_2` (`$0.0840`) retry prior to finalizing the 1-shot Stage-2D protocol. For M1/M2 scaling, `anonymize_model_full(..., opaque_ids=True)` emits non-contiguous 6-hex SHA-256 IDs (and includes `Material:AirGap`), and M2 applies an early-abort gate on Round-1 12k truncation to protect mean output cost (`2,000` tok/call).

## Run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v test_pilot   # 16 deterministic offline unit tests
```

Reproduce simulator controls (`$0`) and live experiments:

```sh
python pilot.py controls --energyplus "$(command -v energyplus)" --cases 10
python search_control.py --energyplus "$(command -v energyplus)" --cases 10
python transfer.py controls --energyplus "$(command -v energyplus)" --jobs 4
python hard_pilot.py controls --energyplus "$(command -v energyplus)"
python coupled_pilot.py controls --energyplus "$(command -v energyplus)"
python crossover_pilot.py controls --energyplus "$(command -v energyplus)" --max-rounds 1 --cases D3_MediumOffice_Roof D1_LargeOffice_CoolCoil D2_LargeOffice_OAEcon --csv-out crossover-controls.csv
python unknown_zone_audit.py --energyplus "$(command -v energyplus)" --out unknown-zone-complexity.csv --climate-out climate-observability.csv

# Live Kimi runs (MOONSHOT_API_KEY or Windows Credential Manager):
python pilot.py kimi --energyplus "$(command -v energyplus)" --cases 10 --budget-usd 3.0
python transfer.py kimi --energyplus "$(command -v energyplus)" --budget-usd 1.8
python hard_pilot.py kimi --energyplus "$(command -v energyplus)" --budget-usd 5.0
python coupled_pilot.py kimi --energyplus "$(command -v energyplus)" --budget-usd 4.5
python crossover_pilot.py kimi --energyplus "$(command -v energyplus)" --budget-usd 1.74 --max-rounds 1 --cases D3_MediumOffice_Roof D1_LargeOffice_CoolCoil D2_LargeOffice_OAEcon --arms full nogeom_hvac bm25_50k hierarchical_summary --csv-out kimi-crossover-pilot-results.csv
python effort_calibration.py --energyplus "$(command -v energyplus)" --budget-usd 0.52 --out kimi-effort-calibration.csv
```

## Measured Stage-2D 3-tier crossover (`crossover_pilot.py`, $1.482)

| Method (`<=1 round`, `max_zone_rmse_c <= 0.2 °C`) | D3 Roof (Geom.) | D1 CoolCoil | D2 OAEcon | Total (3) | Prop. | Prompt (Cached) | Output (Reas.) | Cost (USD) |
|---|:---:|:---:|:---:|:---:|---:|---:|---:|---:|
| Damaged (`max_z`: 1.87 / 1.59 / 0.003 °C) / Oracle (`0.0 °C`) | fail / pass | fail / pass | fail / pass | 0/3 / 3/3 | — | — | — | $0.0000 |
| `classical_search_r1` (@1; solves in 7 / 2 / 2 prop.) | fail (@7) | fail (@2) | fail (@2) | **0/3 (0%)** | 3 (11 scan) | — | — | $0.0000 |
| `hierarchical_summary` (missing unlisted classes) | **fail (12k len)** | **fail (12k len)** | **fail (12k len)** | **0/3 (0%)** | 3 | 19,766 (7,424) | 36,000 (35,991) | **$0.3862** |
| `bm25_50k` (50k chars, broad query) | **fail (wrong fan)** | pass (0.0 °C) | pass (0.0 °C) | **2/3 (66.7%)** | 3 | 44,434 (336) | 7,615 (7,441) | $0.1644 |
| `nogeom_hvac` (geometry stripped) | **fail (12k len)** | pass (0.0 °C) | pass (0.0 °C) | **2/3 (66.7%)** | 3 | 169,781 (28,672) | 15,523 (15,421) | $0.4432 |
| `full` (100% lossless; sole envelope winner) | **pass (0.0 °C)** | **pass (0.0 °C)** | **pass (0.0 °C)** | **3/3 (100%)** | 3 | 260,099 (41,984) | 4,312 (4,171) | **$0.4877** |

## Structural & 24k/50k-BM25 coverage audit (all 16 pinned DOE models)

Measured via `unknown_zone_audit.py` ([unknown-zone-complexity.csv](unknown-zone-complexity.csv)); **11/16 yield 0% temperature schedule coverage even at 50k BM25** while all 16 fit within 1M tokens (`max` `OutPatient` = 1,232,705 chars ~363k tokens). Across 3 TMY3 climates (`climate-observability.csv`), **8/9** Stage-2D faults pass observability (`Phoenix OAEcon` correctly excluded at `0.00679` NRMSE).

| Building | Zones | Therm. | SPMs | Unkn. Edits | Valid 2-Fault Pairs | Full (Chars) | NoGeom-HVAC | Hier. | BM25 24k / 50k |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Small Office | 6 | 5 | 1 | 60 | 1,620 | 152,810 | 110,205 | 9,944 | 5/7 / 7/7 |
| Full Service Restaurant | 3 | 2 | 1 | 32 | 384 | 98,651 | 84,634 | 7,083 | 9/9 / 9/9 |
| Medium Office | 18 | 15 | 4 | 210 | 21,315 | 265,096 | 163,064 | 16,921 | **1/8 / 0/8** |
| Warehouse | 3 | 3 | 0 | 24 | 240 | 88,772 | 63,585 | 4,602 | 5/5 / 5/5 |
| Quick Service Restaurant | 3 | 2 | 1 | 32 | 384 | 97,378 | 83,408 | 7,089 | 9/9 / 9/9 |
| Stand-alone Retail | 5 | 5 | 0 | 20 | 180 | 117,727 | 90,529 | 6,577 | 1/3 / 3/3 |
| Midrise Apartment | 27 | 27 | 1 | 540 | 143,100 | 553,867 | 403,648 | 33,024 | **0/11 / 0/11** |
| Small Hotel | 67 | 63 | 1 | 1,134 | 637,875 | 1,027,247 | 599,679 | 51,731 | **0/10 / 0/10** |
| Primary School | 25 | 25 | 7 | 600 | 176,400 | 463,848 | 314,455 | 30,864 | **0/13 / 0/13** |
| Large Office | 19 | 16 | 10 | 288 | 40,176 | 325,940 | 222,935 | 22,148 | **0/10 / 0/10** |
| Secondary School | 46 | 46 | 9 | 1,196 | 707,434 | 827,970 | 493,542 | 49,492 | **0/14 / 0/14** |
| Hospital | 55 | 55 | 9 | 1,870 | 1,732,555 | 871,986 | 538,477 | 50,761 | **0/18 / 0/18** |
| Large Hotel | 22 | 22 | 7 | 792 | 306,504 | 451,951 | 302,107 | 27,889 | **0/19 / 0/19** |
| OutPatient | 118 | 2 | 5 | 52 | 1,014 | 1,232,705 | 632,741 | 56,032 | **0/14 / 0/14** |
| Strip Mall | 10 | 10 | 0 | 20 | 190 | 233,885 | 164,649 | 12,274 | **0/2 / 0/2** |
| SuperMarket | 6 | 6 | 1 | 72 | 2,376 | 202,626 | 175,095 | 10,299 | **0/7 / 0/7** |

## Repository contents

| Path | Contents |
|---|---|
| `simulation.py`, `methods.py`, `kimi_client.py` | 16-model/3-climate pinned registry, `patched_general`, `traces_all_zones`, `anonymize_model_full`, `bm25_50k`, metered Kimi client |
| `pilot.py`, `transfer.py`, `hard_pilot.py`, `coupled_pilot.py`, `crossover_pilot.py`, `effort_calibration.py` | Stage-1, Transfer, Stage-2A/2B, Stage-2C, Stage-2D 3-tier crossover, and dual-regime `low`/`high`/`max` effort runners |
| `search_control.py`, `unknown_zone_audit.py`, `test_pilot.py` | Classical search controls, 16-model & 3-climate audits, and offline unit tests (`18/18` passing) |
| `requirements.txt`, `run-windows.ps1`, `windows_key.py`, `LICENSE` | Dependencies, Windows launcher, Credential Manager helper, MIT license |
| `controls.csv`, `search-controls.csv`, `coverage.csv`, `transfer-controls.csv`, `stage2c-fair-controls.csv`, `crossover-controls.csv`, `unknown-zone-complexity.csv`, `climate-observability.csv` | Deterministic simulator controls, fair `classical_search_v2`, all-zone thermal checks, 16-model audit, and 3-climate observability |
| `kimi-pilot-results.csv`, `kimi-transfer-results.csv`, `kimi-transfer-calls.csv`, `kimi-stage2-pilot-results.csv`, `kimi-coupled-pilot-results.csv`, `kimi-crossover-pilot-results.csv`, `kimi-effort-calibration.csv` | Complete live telemetry across 92 evaluated `kimi-k3.1-pro` calls ($9.585; 93 ledger calls, $9.669 total) |
| `Research-Plan.pdf`, `REVIEWER_BRIEF.md`, `TRANSFER.md` | Canonical 2-page research plan ($1,062.68 exact budget), reviewer brief, and transfer report |
