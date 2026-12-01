# Recovering Silent Schedule Faults in Building Energy Models

Can native long-context reasoning reduce simulator evaluations when repairing misassigned or hidden thermal schedule faults in EnergyPlus? Across **all 10/10** Chicago DOE commercial reference buildings plus an observable Chicago swimming-pool transfer cell (**11 observable Stage-1 cases**), `kimi-k3.1-pro` recovered **11/11 (100%)** across every context arm (`bm25`: 11 proposals, $0.172; `graph_context`: 12 proposals, $0.073; `full`: 11 proposals, $1.940; Stage-1 total **$2.185**), compared with **7/11** for 1-shot peer graph heuristics and **8/11** for classical two-proposal search (which needed 28 open-week proposals across the 10 development models).

Because known-zone `graph_context` matched `full` at **26.5× lower cost** in Stage 1, we built and ran a live **6-case Stage-2 blind-physics pilot (`hard_pilot.py`, $2.213 across 20 calls)** with **SHA-256 anonymized schedule names (`TEMP_SCH_01..NN`)**, **multi-utility residuals (`Electricity:Facility + NaturalGas:Facility`)** split by weekday/weekend, **withheld zone hints (`unknown_zone_multi_utility`)**, and a **geometry-stripped whole-building baseline (`nogeom_hvac`)**. All three arms recovered **6/6 (100%)**, while fixing static-prefix message ordering raised round-2 prefix caching from **0.14%** (Stage 1) to **96.8%–96.9%**, reducing round-2 full-model calls to **$0.021–$0.024**.

## Experimental design

```mermaid
flowchart LR
  A[Pinned DOE model] --> B[Fault injection + optional anonymization]
  A --> V[Reference traces]
  B --> G[Classical search & nogeom_hvac]
  B --> R[BM25 / Graph / NoGeom-HVAC / Full]
  V --> D[Open-week weekday/weekend residuals]
  D --> R
  R --> P[Proposal 1 JSON patch]
  P --> S[Open-week EnergyPlus simulation]
  S --> Q[Multi-turn feedback rounds 2-3]
  G --> H[Held-out EnergyPlus days 22-28]
  P --> H
  Q --> H
  V --> H
```

The loader retrieves DOE Reference Building IDFs and TMY3 weather files from EnergyPlus commit `ed759b17eef57ce5c55f8963e4b4e209f405158e` after verifying Git blob SHA-1 digests. [Input collection](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles) · [Weather data](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/weather)

- **Controls (`methods.py`, `search_control.py`).** Damaged models must fail on both weeks; exact inverse patches must pass. `graph_patch` and `ranked_schedule_edits` strictly exclude no-op `current[field]` edits and rank legal substitutions by peer thermostat frequency.
- **Kimi configuration (`kimi_client.py`).** All live runs use `kimi-k3.1-pro` (1,048,576-token context), `reasoning_effort="high"`, and `max_completion_tokens=12,000`. Static `Model records` precede dynamic diagnostics to enable prefix caching across multi-turn feedback rounds. Pre-flight `/tokenizers/estimate-token-count` and SQLite reservations (`calls.sqlite`) enforce hard spend caps and idempotent replay.
- **Verifier (`simulation.py`).** Open week: days 8–14; hidden held-out week: days 22–28 (January for heating faults, July for cooling faults), 168 aligned hourly timestamps. Stage 1 requires electricity NRMSE ≤ 0.01 and zone temperature RMSE ≤ 0.2 °C; Stage 2 (`score_multi`) additionally enforces `NaturalGas:Facility` NRMSE ≤ 0.01 when peak reference gas > 0 (and evaluates `unknown_zone_multi_utility` without exposing zone temperature to the solver).

## Run

Python 3.10+ and EnergyPlus 22.1.0 (`ed759b17ee`) are required. Run unit tests (`7/7` offline checks) without EnergyPlus or credentials:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v test_pilot
```

Reproduce simulator controls (`$0` API cost) and live Kimi runs:

```sh
python pilot.py controls --energyplus "$(command -v energyplus)" --cases 10
python search_control.py --energyplus "$(command -v energyplus)" --cases 10
python transfer.py controls --energyplus "$(command -v energyplus)" --jobs 4
python hard_pilot.py controls --energyplus "$(command -v energyplus)"
python unknown_zone_audit.py --energyplus "$(command -v energyplus)" --out unknown-zone-complexity.csv

# With MOONSHOT_API_KEY set or stored via windows_key.py:
python pilot.py kimi --energyplus "$(command -v energyplus)" --cases 10 --budget-usd 3.0
python transfer.py kimi --energyplus "$(command -v energyplus)" --budget-usd 1.8
python hard_pilot.py kimi --energyplus "$(command -v energyplus)" --budget-usd 5.0
```

## Measured Stage-1 & Transfer results (11 observable cases, $2.185)

All 10 Chicago development buildings plus 4 prespecified transfer cells (`Hospital` / `SwimmingPool` × `Chicago` / `Phoenix`, `1/4` observable on `SwimmingPool-Chicago`) were evaluated live on `kimi-k3.1-pro` (`2026-12-01`). Every passing Kimi repair achieved exact `0.0` power NRMSE and `0.0 °C` zone RMSE.

| Building / Cohort | Damaged RMSE (°C) | 1-shot graph | Search (≤2) | BM25 (prop.) | Graph ctx (prop.) | Full (prop.) | Full prompt tokens |
|---|---:|:---:|:---:|:---:|:---:|:---:|---:|
| Small Office | 3.435 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 45,757 |
| Full Service Restaurant | 1.847 | × | × (11 to stop) | ✓ (1) | ✓ (1) | ✓ (1) | 29,837 |
| Medium Office | 4.084 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 76,518 |
| Warehouse | 7.595 | × | × (8 to stop) | ✓ (1) | ✓ (1) | ✓ (1) | 26,653 |
| Quick Service Restaurant | 1.632 | × | ✓ (2) | ✓ (1) | ✓ (2) | ✓ (1) | 29,355 |
| Stand-alone Retail | 2.713 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 34,523 |
| Midrise Apartment | 2.007 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 154,640 |
| Small Hotel | 3.203 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 298,291 |
| Primary School | 2.220 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 137,892 |
| Large Office | 3.066 | ✓ | ✓ (1) | ✓ (1) | ✓ (1) | ✓ (1) | 95,477 |
| **Development (10/10)** | **0/10** | **7/10** | **8/10 (13 prop.)** | **10/10 (10)** | **10/10 (11)** | **10/10 (10)** | **928,943** |
| **Transfer (`1/4` obs.: Pool-Chicago)** | **0.463** | **0/1** | **0/1 (2 prop.)** | **1/1 (1)** | **1/1 (1)** | **1/1 (1)** | **31,263** |
| **Combined Stage-1 (11 obs.)** | **0/11** | **7/11** | **8/11 (15 prop.)** | **11/11 (11)** | **11/11 (12)** | **11/11 (11)** | **960,206** |

Across all 34 Stage-1 API calls (31 development + 3 transfer), `bm25` spent **$0.1717** (`75,859` prompt / `2,001` completion), `graph_context` spent **$0.0732** (`25,059` prompt / `2,401` completion), and `full` spent **$1.9396** (`960,206` prompt / `2,032` completion). Raw per-call records are in [kimi-pilot-results.csv](kimi-pilot-results.csv) and [kimi-transfer-calls.csv](kimi-transfer-calls.csv).

## Measured Stage-2 blind-physics pilot (`hard_pilot.py`, $2.213)

To eliminate Stage-1 semantic name shortcuts (where `coverage.csv` showed `bm25` lacked full schedule definitions on 7/10 models yet passed from names alone) and test multi-utility unknown-zone repair, `hard_pilot.py` evaluated 6 cases across two regimes (up to 3 true multi-turn rounds; static model prefix first):
- **Regime 2A (`anonymized_known_zone`, 4 models up to 298.5k tokens):** all temperature schedules renamed via SHA-256 to `TEMP_SCH_01..NN`.
- **Regime 2B (`unknown_zone_multi_utility`, `Warehouse` + `FullServiceRestaurant`):** anonymized schedules, **affected zone withheld**, only whole-building `Electricity:Facility + NaturalGas:Facility` weekday/weekend residuals exposed.

| Arm (`hard_pilot.py`) | Regime 2A (4) | Regime 2B (2) | Total (6) | Proposals | Prompt tokens | Cached tokens | Output (Reasoning) | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Damaged / Oracle | 0/4 – 4/4 | 0/2 – 2/2 | 0/6 – 6/6 | — | — | — | — | $0.0000 |
| `bm25` (24k char cap) | **4/4** | **2/2** | **6/6** | 6 | 43,929 | 0 | 1,685 (1,420) | $0.1047 |
| `nogeom_hvac` (no 3D surfaces) | **4/4** | **2/2** | **6/6** | 7 | 428,853 | 25,872 | 3,440 (3,134) | $0.8455 |
| `full` (complete epJSON) | **4/4** | **2/2** | **6/6** | 7 | 664,339 | 53,968 | 3,153 (2,847) | $1.2631 |
| **Stage-2 Total (20 calls)** | **12/12** | **6/6** | **18/18** | **20** | **1,137,121** | **79,840** | **8,278 (7,401)** | **$2.2133** |

**Key Stage-2 findings ([kimi-stage2-pilot-results.csv](kimi-stage2-pilot-results.csv)):**
1. **96.8%–96.9% multi-turn prefix caching verified live:** on `FullServiceRestaurant` (`unknown_zone_multi_utility`), both `nogeom_hvac` and `full` initially selected `Kitchen DualSPSched`, then diagnosed `Dining DualSPSched` on round 2 using `1,667` and `1,282` reasoning tokens with **`25,872 / 26,741` (96.75%)** and **`29,904 / 30,852` (96.93%)** cached input tokens ($0.024 and $0.021 for round 2).
2. **`nogeom_hvac` is a strong, essential baseline:** stripping 3D surface geometry cut `full` token volume by 35% (`428,853` vs `664,339`) and cost by 33% (`$0.846` vs `$1.263`) at identical `6/6` accuracy.
3. **Why 2–3-thermostat buildings did not break `bm25` yet:** `Warehouse` (3 thermostats) and `FullServiceRestaurant` (2 thermostats) fit inside `bm25`'s 24k-char window. Full-scale Stage 2 specifically targets **15–67-zone unknown-zone and coupled 2-fault cases** where 24k-char retrieval drops thermostat/schedule coverage below 100%.

## Stage-2 structural scaling audit (all 10 models)

Measured via `unknown_zone_audit.py` ([unknown-zone-complexity.csv](unknown-zone-complexity.csv)):

| Building | Zones | Thermostats | Known-zone single | Unknown-zone single | Valid 2-fault pairs | Full chars | NoGeom-HVAC chars | Graph ctx chars |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Small Office | 6 | 5 | 12 | 60 | 1,620 | 152,853 | 110,248 | 3,308 |
| Full Service Restaurant | 3 | 2 | 16 | 32 | 384 | 98,659 | 84,642 | 3,155 |
| Medium Office | 18 | 15 | 14 | 210 | 21,315 | 265,119 | 163,087 | 5,537 |
| Warehouse | 3 | 3 | 8 | 24 | 240 | 88,784 | 63,597 | 2,443 |
| Quick Service Restaurant | 3 | 2 | 16 | 32 | 384 | 97,370 | 83,400 | 3,148 |
| Stand-alone Retail | 5 | 5 | 4 | 20 | 180 | 117,735 | 90,537 | 2,743 |
| Midrise Apartment | 27 | 27 | 20 | 540 | 143,100 | 553,867 | 403,648 | 8,139 |
| Small Hotel | 67 | 63 | 18 | 1,134 | 637,875 | 1,027,256 | 599,688 | 14,217 |
| Primary School | 25 | 25 | 24 | 600 | 176,400 | 463,871 | 314,478 | 10,151 |
| Large Office | 19 | 16 | 18 | 288 | 40,176 | 325,983 | 222,978 | 6,115 |

## Repository contents

| Path | Contents |
|---|---|
| `simulation.py` | Source manifest, single/multi-edit patchers, `Electricity` + `NaturalGas` EnergyPlus runners, held-out verifiers |
| `methods.py` | BM25, `nogeom_hvac`, `graph_context`, SHA-256 schedule anonymization, weekday/weekend diagnostics, no-op-free graph baselines |
| `kimi_client.py` | OpenAI-compatible Kimi client, token estimator, SQLite ledger, retries |
| `pilot.py`, `transfer.py`, `hard_pilot.py` | Stage-1 (10 buildings), external transfer (4 cells), and Stage-2 blind-physics runners |
| `search_control.py`, `unknown_zone_audit.py` | Deterministic search baseline and structural complexity audit |
| `test_pilot.py` | Offline unit tests (`7/7` passing) |
| `kimi-pilot-results.csv`, `kimi-transfer-calls.csv`, `kimi-stage2-pilot-results.csv` | Complete live telemetry across 54 `kimi-k3.1-pro` calls ($4.398 total spend) |
| `controls.csv`, `search-controls.csv`, `coverage.csv`, `transfer-controls.csv`, `unknown-zone-complexity.csv` | Deterministic simulator controls and structural audits |
| `Research-Plan.pdf`, `REVIEWER_BRIEF.md`, `TRANSFER.md`, `LICENSE` | Two-page research plan ($757.00 grounded budget), reviewer brief, transfer report, MIT license |
