# When Does Native Long-Context Reasoning Beat Compact Retrieval in Building Energy Fault Repair?

Can native long-context reasoning reduce simulator evaluations when repairing misassigned, anonymized, or coupled thermal faults in EnergyPlus? Across **78 live `kimi-k3.1-pro` calls ($7.734 actual spend)** spanning four EnergyPlus 22.1.0 cohorts, we demonstrate a sharp retrieval-vs-context boundary:
- **Stage 1 + Transfer (11 distinct observable cases: 10/10 Chicago DOE buildings + 1/4 observable `SwimmingPool-Chicago`):** All three Kimi arms recovered **11/11 (100%)** vs **7/11** for 1-shot graph heuristics and **8/11** for classical two-proposal search (`$2.185` total; `graph_context` matched `full` at **26.5x** lower cost).
- **Stage 2A/2B (`hard_pilot.py`, 6 cases = 4 `anonymized_known_zone` + 2 `unknown_zone_multi_utility`, `$2.213`):** With SHA-256 anonymized schedules (`TEMP_SCH_01..NN`), weekday/weekend `Electricity + NaturalGas` diagnostics, and true multi-turn history, all three Kimi arms scored **6/6 (100%)** (`classical_search_r3` also scored **4/4** in 1 proposal on known-zone 2A via peer frequencies), while Round-2 prefix caching reached **96.75%–96.93%** on `FullServiceRestaurant`. However, 24k-char `bm25` only succeeded because 2–3-thermostat models fit inside 24k chars (`5/5` and `9/9` schedule coverage).
- **Stage 2C Coupled 2-Fault Plant/Loop Pilot (`coupled_pilot.py`, 4 large 19–55-zone models up to 872k chars, `$3.271`):** When two `SetpointManager:Scheduled` objects sharing a unique plant loop (`0` peers) are corrupted without object hints on buildings where fair `bm25` captures `0/10`–`0/18` temperature schedules, **`classical_search_r3` failed `0/4 (0%)`** and **fair `bm25` failed `2/4 (50%)`** while burning **`64,279` output (`63,741` reasoning) tokens** (`$0.762`, hitting the 12k truncation ceiling on `PrimarySchool`). By contrast, **`hierarchical_summary` (`4/4`, `$0.125`)**, **`nogeom_hvac` (`4/4`, `$0.949`)**, and **`full` (`4/4`, `$1.435`)** all achieved **100% first-round recovery**—making `hierarchical_summary` **6.1x cheaper than failing `bm25`**.
- **Empirical `reasoning_effort` Calibration (`effort_calibration.py`, `$0.065`):** On `LargeOffice` (`hierarchical_summary`), `low`, `high`, and `max` all passed round 1 (`183`, `352`, and `1,800` output tokens; `120`, `289`, and `1,711` reasoning tokens; `8.6s`, `14.4s`, `79.7s`).

## Experimental design

```mermaid
flowchart LR
  A[Pinned DOE model] --> B[Fault injection + SHA-256 anonymization]
  A --> V[Reference traces]
  B --> G[Classical search / BM25 / Hierarchical / NoGeom / Full]
  V --> D[Open-week weekday/weekend Elec+Gas]
  D --> G
  G --> P[JSON edit array 1-2 patches]
  P --> S[Open-week EnergyPlus simulation]
  S --> Q[Multi-turn prefix-cached feedback]
  P --> H[Held-out EnergyPlus days 22-28]
  Q --> H
  V --> H
```

The loader retrieves DOE Reference Building IDFs and TMY3 weather files from EnergyPlus commit `ed759b17eef57ce5c55f8963e4b4e209f405158e` after verifying Git blob SHA-1 digests. [Input collection](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles) · [Weather data](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/weather)

- **Controls (`methods.py`, `search_control.py`).** `graph_patch` and `ranked_schedule_edits` exclude no-op `current[field]` edits. `unknown_object_search` searches `SetpointManager:Scheduled` edits deterministically without subsystem hints.
- **Kimi configuration (`kimi_client.py`).** `kimi-k3.1-pro` (1,048,576 context), configurable `reasoning_effort` (`low`/`high`/`max`, default `high`), `max_completion_tokens=12,000`, `timeout=600s`. Static `Model records` precede dynamic diagnostics in every runner.
- **Verifier (`simulation.py`).** Open week: days 8–14; held-out week: days 22–28 (168 hourly points). `score_multi` requires `Electricity:Facility` NRMSE <= 0.01, `NaturalGas:Facility` NRMSE <= 0.01 (when peak gas > 0), and true affected-zone temperature RMSE <= 0.2 °C when zone checks apply.

## Run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v test_pilot
```

Reproduce simulator controls (`$0`) and live experiments:

```sh
python pilot.py controls --energyplus "$(command -v energyplus)" --cases 10
python search_control.py --energyplus "$(command -v energyplus)" --cases 10
python transfer.py controls --energyplus "$(command -v energyplus)" --jobs 4
python hard_pilot.py controls --energyplus "$(command -v energyplus)"
python coupled_pilot.py controls --energyplus "$(command -v energyplus)"
python unknown_zone_audit.py --energyplus "$(command -v energyplus)" --out unknown-zone-complexity.csv

# Live Kimi runs (MOONSHOT_API_KEY or Windows Credential Manager):
python pilot.py kimi --energyplus "$(command -v energyplus)" --cases 10 --budget-usd 3.0
python transfer.py kimi --energyplus "$(command -v energyplus)" --budget-usd 1.8
python hard_pilot.py kimi --energyplus "$(command -v energyplus)" --budget-usd 5.0
python coupled_pilot.py kimi --energyplus "$(command -v energyplus)" --budget-usd 4.5
python effort_calibration.py --energyplus "$(command -v energyplus)" --budget-usd 0.60
```

## Measured Stage-1 & Transfer results (11 distinct cases, $2.185)

| Building / Cohort | Damaged RMSE (°C) | 1-shot graph | Search (<=2) | BM25 (prop.) | Graph ctx (prop.) | Full (prop.) | Full prompt tokens |
|---|---:|:---:|:---:|:---:|:---:|:---:|---:|
| Small Office | 3.435 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 45,757 |
| Full Service Restaurant | 1.847 | fail | fail (11 to stop) | pass (1) | pass (1) | pass (1) | 29,837 |
| Medium Office | 4.084 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 76,518 |
| Warehouse | 7.595 | fail | fail (8 to stop) | pass (1) | pass (1) | pass (1) | 26,653 |
| Quick Service Restaurant | 1.632 | fail | pass (2) | pass (1) | pass (2) | pass (1) | 29,355 |
| Stand-alone Retail | 2.713 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 34,523 |
| Midrise Apartment | 2.007 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 154,640 |
| Small Hotel | 3.203 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 298,291 |
| Primary School | 2.220 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 141,549 |
| Large Office | 3.066 | pass | pass (1) | pass (1) | pass (1) | pass (1) | 91,820 |
| **Development (10/10)** | **0/10** | **7/10** | **8/10 (13 prop.)** | **10/10 (10)** | **10/10 (11)** | **10/10 (10)** | **928,943** |
| **Transfer (1/4 obs.: Pool-Chicago)** | **0.463** | **0/1** | **0/1 (2 prop.)** | **1/1 (1)** | **1/1 (1)** | **1/1 (1)** | **31,263** |
| **Combined Stage-1 (11 obs.)** | **0/11** | **7/11** | **8/11 (15 prop.)** | **11/11 (11)** | **11/11 (12)** | **11/11 (11)** | **960,206** |

Across all 34 Stage-1 API calls (`kimi-pilot-results.csv` + `kimi-transfer-calls.csv`): `bm25` spent **$0.1717** (`75,859` prompt, `0` cached, `2,001` output, `1,498` reasoning), `graph_context` spent **$0.0732** (`25,059` prompt, `512` cached, `2,401` output, `1,856` reasoning), and `full` spent **$1.9397** (`960,206` prompt, `592` cached, `2,032` output, `1,529` reasoning). Total Stage-1+Transfer cached ratio was `1,104 / 1,061,124 = 0.104%` (`0.10%`, because 33/34 calls terminated on Round 1).

## Measured Stage-2A/2B blind-physics pilot (`hard_pilot.py`, $2.213)

| Arm (`hard_pilot.py`) | Anon. Zone 2A (4) | Unknown Zone 2B (2) | Total (6) | Proposals | Prompt tokens | Cached | Output (Reasoning) | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Damaged input | 0/4 | 0/2 | 0/6 | — | — | — | — | $0.0000 |
| Oracle inverse | 4/4 | 2/2 | 6/6 | — | — | — | — | $0.0000 |
| `classical_search_r3` (2A only) | 4/4 | — | 4/4 (2A) | 4 | — | — | — | $0.0000 |
| `bm25` (24k char cap) | 4/4 | 2/2 | 6/6 | 6 | 43,929 | 0 | 1,685 (1,420) | $0.1047 |
| `nogeom_hvac` (no 3D surfaces) | 4/4 | 2/2 | 6/6 | 7 | 428,853 | 25,872 | 3,440 (3,134) | $0.8455 |
| `full` (complete epJSON) | 4/4 | 2/2 | 6/6 | 7 | 664,339 | 53,968 | 3,153 (2,847) | $1.2631 |
| **Stage-2A/2B Total (20 calls)** | **12/12** | **6/6** | **18/18** | **20** | **1,137,121** | **79,840** | **8,278 (7,401)** | **$2.2133** |

On `FullServiceRestaurant` (`unknown_zone_multi_utility`), `nogeom_hvac_2` and `full_2` self-corrected on Round 2 with **96.75%** (`25,872 / 26,741`) and **96.93%** (`29,904 / 30,852`) prefix caching (`$0.0240` and `$0.0211`), because multi-turn >25k-token prompts triggered Moonshot KV caching.

## Measured Stage-2C coupled 2-fault plant/loop pilot (`coupled_pilot.py`, $3.271)

Tested across four large commercial buildings (`LargeOffice`, `PrimarySchool`, `SecondarySchool`, `Hospital`: 19–55 zones, 326k–872k chars) with SHA-256 anonymized schedules, **0 remaining peers**, **no object/zone hint**, and building-wide `Electricity + NaturalGas` weekday/weekend residuals ([kimi-coupled-pilot-results.csv](kimi-coupled-pilot-results.csv)):

| Method (`coupled_pilot.py`) | LargeOffice | PrimarySchool | SecondarySchool | Hospital | Total (4) | Proposals | Prompt (Cached) | Output (Reas.) | Cost (USD) |
|---|:---:|:---:|:---:|:---:|:---:|---:|---:|---:|---:|
| Damaged / Oracle | 0/1 – 1/1 | 0/1 – 1/1 | 0/1 – 1/1 | 0/1 – 1/1 | 0/4 – 4/4 | — | — | — | $0.0000 |
| `classical_search_r3` (unknown obj.) | fail (3) | fail (3) | fail (3) | fail (3) | **0/4** | 12 | — | — | $0.0000 |
| `bm25` (fair HVAC+sched query, 24k) | pass (1) | **fail (3)** | pass (2) | **fail (3)** | **2/4 (50%)** | 9 | 73,947 (16,128) | 64,279 (63,741) | **$0.7617** |
| `hierarchical_summary` (10k–16k tok) | pass (1) | pass (1) | pass (1) | pass (1) | **4/4 (100%)** | 4 | 48,621 (0) | 2,809 (2,503) | **$0.1253** |
| `nogeom_hvac` (62k–153k tok) | pass (1) | pass (1) | pass (1) | pass (1) | **4/4 (100%)** | 4 | 456,943 (0) | 3,511 (3,257) | **$0.9490** |
| `full` (92k–255k tok) | pass (1) | pass (1) | pass (1) | pass (1) | **4/4 (100%)** | 4 | 741,864 (64,000) | 6,642 (6,388) | **$1.4349** |

On `LargeOffice` effort calibration ([kimi-effort-calibration.csv](kimi-effort-calibration.csv)), `low`, `high`, and `max` all passed Round 1 using `183` (`120` reasoning, 8.6s, `$0.0159`), `352` (`289` reasoning, 14.4s, `$0.0176`), and `1,800` (`1,711` reasoning, 79.7s, `$0.0320`) completion tokens.

## Structural & fair-BM25 coverage audit (all 12 pinned models)

Measured via `unknown_zone_audit.py` ([unknown-zone-complexity.csv](unknown-zone-complexity.csv)):

| Building | Zones | Therm. | SPMs | Known Edits | Unknown Edits | Valid 2-Fault Pairs | Full (Chars) | NoGeom-HVAC | Hier. Summary | Graph Ctx | BM25 Temp Sched Cov. |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Small Office | 6 | 5 | 1 | 12 | 60 | 1,620 | 152,853 | 110,248 | 9,987 | 3,308 | 5/7 |
| Full Service Restaurant | 3 | 2 | 1 | 16 | 32 | 384 | 98,659 | 84,642 | 7,091 | 3,155 | 9/9 |
| Medium Office | 18 | 15 | 4 | 14 | 210 | 21,315 | 265,119 | 163,087 | 16,944 | 5,537 | 1/8 |
| Warehouse | 3 | 3 | 0 | 8 | 24 | 240 | 88,784 | 63,597 | 4,614 | 2,443 | 5/5 |
| Quick Service Restaurant | 3 | 2 | 1 | 16 | 32 | 384 | 97,370 | 83,400 | 7,081 | 3,148 | 9/9 |
| Stand-alone Retail | 5 | 5 | 0 | 4 | 20 | 180 | 117,735 | 90,537 | 6,585 | 2,743 | 1/3 |
| Midrise Apartment | 27 | 27 | 1 | 20 | 540 | 143,100 | 553,867 | 403,648 | 33,024 | 8,139 | **0/11** |
| Small Hotel | 67 | 63 | 1 | 18 | 1,134 | 637,875 | 1,027,256 | 599,688 | 51,740 | 14,217 | **0/10** |
| Primary School | 25 | 25 | 7 | 24 | 600 | 176,400 | 463,871 | 314,478 | 30,887 | 10,151 | **0/13** |
| Large Office | 19 | 16 | 10 | 18 | 288 | 40,176 | 325,983 | 222,978 | 22,191 | 6,115 | **0/10** |
| Hospital | 55 | 55 | 9 | 34 | 1,870 | 1,732,555 | 871,991 | 538,482 | 50,766 | 17,313 | **0/18** |
| Secondary School | 46 | 46 | 9 | 26 | 1,196 | 707,434 | 827,993 | 493,565 | 49,515 | 14,787 | **0/14** |

## Repository contents

| Path | Contents |
|---|---|
| `simulation.py`, `methods.py`, `kimi_client.py` | EnergyPlus manifest, `patched_any`, `Electricity+NaturalGas` verifier, SHA-256 anonymizer, `hierarchical_summary`, `nogeom_hvac`, metered Kimi client |
| `pilot.py`, `transfer.py`, `hard_pilot.py`, `coupled_pilot.py`, `effort_calibration.py` | Stage-1, Transfer, Stage-2A/2B, Stage-2C coupled 2-fault, and `low`/`high`/`max` effort runners |
| `search_control.py`, `unknown_zone_audit.py`, `test_pilot.py` | Classical search controls, 12-model audit, and offline unit tests (`9/9` passing) |
| `requirements.txt`, `run-windows.ps1`, `windows_key.py`, `LICENSE` | Dependencies, Windows launcher, Credential Manager helper, MIT license |
| `controls.csv`, `search-controls.csv`, `coverage.csv`, `transfer-controls.csv`, `unknown-zone-complexity.csv` | Deterministic simulator controls and structural audits |
| `kimi-pilot-results.csv`, `kimi-transfer-results.csv`, `kimi-transfer-calls.csv`, `kimi-stage2-pilot-results.csv`, `kimi-coupled-pilot-results.csv`, `kimi-effort-calibration.csv` | Complete live telemetry across 78 `kimi-k3.1-pro` calls ($7.734 total spend) |
| `Research-Plan.pdf`, `Pilot-evidence.pdf`, `REVIEWER_BRIEF.md`, `TRANSFER.md` | Research plan ($995.64 grounded budget), reviewer brief, and transfer report |
