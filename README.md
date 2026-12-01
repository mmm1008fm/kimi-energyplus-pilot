# Recovering Silent Schedule Faults in Building Energy Models

Can a long-context model reduce simulator evaluations when repairing misassigned or coupled thermal schedule faults in EnergyPlus? Across eight public Chicago commercial building models and an observable Chicago swimming-pool transfer case (**9 observable cases total**), `kimi-k3.1-pro` recovered **9/9 (100%)** of held-out weather-period traces within a two-proposal budget across all three context policies (`bm25`: 9 proposals, $0.141; `graph_context`: 10 proposals, $0.059; `full`: 9 proposals, $1.470; total spend **$1.670**). By contrast, a two-proposal classical graph-ranked search recovered **6/9 (66.7%)** and required 27 open-week proposals to recover all eight development cases.

In Stage 1 (known affected zone, single fault), compact `graph_context` (2,443–14,217 chars) matched `full` context (up to 1,027,256 chars / 298,291 prompt tokens on `SmallHotel`) at 27× lower API cost. Our Stage-2 structural audit (`unknown_zone_audit.py`) shows why removing the zone localization hint breaks compact single-zone heuristics: across the 10 models, unknown-zone single-fault candidates expand from 4–24 to **20–1,134** edits, and coupled two-fault pairs reach **179,700** (`PrimarySchool`) and **642,411** (`SmallHotel`), motivating full-model 1M-context diagnosis in Stage 2.

## Experimental design

```mermaid
flowchart LR
  A[Pinned reference building] --> B[Redirect schedule reference]
  A --> V[Private reference traces]
  B --> G[Graph baseline & search]
  B --> R[BM25, graph-selected, or full 1M context]
  V --> D[Open-week residuals]
  D --> R
  R --> P[First JSON patch]
  P --> S[Open-week EnergyPlus simulation]
  S --> Q[Revised JSON patch]
  G --> H[Held-out EnergyPlus simulation]
  P --> H
  Q --> H
  V --> H
```

The loader retrieves Chicago reference-building IDFs and TMY3 weather files from EnergyPlus commit `ed759b17eef57ce5c55f8963e4b4e209f405158e`. Git blob digests are verified before conversion to epJSON. Each Stage-1 example redirects one heating or cooling schedule reference to another existing temperature schedule, supplying only the affected zone and open-week residuals. [Input collection](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles) · [Weather data](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/weather)

- **Controls.** The damaged model must fail and the exact inverse patch must pass. The graph baseline follows the affected zone's thermostat reference and ranks substitutions by excess frequency among peer thermostats for the same field.
- **Paired Kimi experiment.** All three arms use `kimi-k3.1-pro`, `reasoning_effort="high"`, a `12,000`-token `max_completion_tokens` ceiling (preventing reasoning truncation on large models), and the same hourly residual summary. The BM25 arm indexes object records with a 24,000-character evidence cap; `graph_context` supplies the affected zone's thermostat, dual setpoints, and all temperature schedules (2,443–14,217 chars across all 10 models); `full` supplies all non-reporting model objects (88,784–1,027,256 chars; 26,653–298,291 prompt tokens in Stage 1). Each arm proposes up to two JSON patches, stopping if open-week loss reaches zero. No local files, network tools, oracle patch, or hidden traces are exposed.
- **Verifier.** Open period: days 8–14; hidden held-out period: days 22–28 (January for heating faults, July for cooling faults), starting Monday under identical weather and sizing inputs. EnergyPlus supplies hourly `Electricity:Facility` (converted from J to W) and affected `Zone Mean Air Temperature`. Passing requires all 168 aligned timestamps with electricity NRMSE ≤ 0.01 and zone temperature RMSE ≤ 0.2 °C.

## Run

Python 3.10+ and EnergyPlus 22.1.0 (`ed759b17ee`) are required. On Windows x64, `run-windows.ps1` can download the pinned 188 MB portable EnergyPlus release into `runs/toolchain`.

```powershell
# Simulator controls, without credentials or API charges.
.\run-windows.ps1 -Mode controls -Cases 8

# Paid paired pilot (reads MOONSHOT_API_KEY from env or Windows Credential Manager).
.\run-windows.ps1 -Mode kimi -Cases 8
```

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python pilot.py controls --energyplus "$(command -v energyplus)" --cases 8
python search_control.py --energyplus "$(command -v energyplus)" --cases 8
python unknown_zone_audit.py --energyplus "$(command -v energyplus)" --out unknown-zone-complexity.csv
# With MOONSHOT_API_KEY set in the environment:
python pilot.py kimi --energyplus "$(command -v energyplus)" --cases 8 --budget-usd 8.0
python transfer.py kimi --energyplus "$(command -v energyplus)" --budget-usd 1.8
```

`kimi_client.py` calls `/v1/tokenizers/estimate-token-count` before dispatch, records a durable reservation in SQLite (`calls.sqlite`), and replays completed requests idempotently without re-charging.

## Measured pilot results (8 development buildings)

All controls and `kimi-k3.1-pro` arms were measured on the held-out weather week (days 22–28) with EnergyPlus 22.1.0 on 2026-12-01. All passing Kimi repairs achieved exact `0.0` power NRMSE and `0.0 °C` zone temperature RMSE.

| Building | Damaged RMSE (°C) | Graph (1-shot) | Search (≤2) | BM25 1st | BM25 rev | Graph ctx 1st | Graph ctx rev | Full 1st | Full rev |
|---|---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| Small Office | 3.435 | ✓ | ✓ (1) | ✓ | — | ✓ | — | ✓ | — |
| Full Service Restaurant | 1.847 | × | × (11) | ✓ | — | ✓ | — | ✓ | — |
| Medium Office | 4.084 | ✓ | ✓ (1) | ✓ | — | ✓ | — | ✓ | — |
| Warehouse | 7.595 | × | × (9) | ✓ | — | ✓ | — | ✓ | — |
| Quick Service Restaurant | 1.632 | × | ✓ (2) | ✓ | — | × | ✓ | ✓ | — |
| Stand-alone Retail | 2.713 | ✓ | ✓ (1) | ✓ | — | ✓ | — | ✓ | — |
| Midrise Apartment | 2.007 | ✓ | ✓ (1) | ✓ | — | ✓ | — | ✓ | — |
| Small Hotel | 3.203 | ✓ | ✓ (1) | ✓ | — | ✓ | — | ✓ | — |
| **Total (Primary 8)** | **0/8** | **5/8** | **6/8 (11 prop.)** | **8/8** | **8/8** | **7/8** | **8/8 (9 prop.)** | **8/8** | **8/8** |

*Note:* Cases 9–10 (`PrimarySchool` damaged RMSE 2.220 °C, `LargeOffice` 3.066 °C) were evaluated in simulator-only controls (`7/10` graph 1-shot, `8/10` two-proposal search, `10/10` search in 29 proposals) and reserved for extended calibration.

### Arm telemetry and cost breakdown (Primary 8 buildings)

| Method | Held-out pass | Total proposals | Prompt tokens | Cached tokens | Completion tokens | Reasoning tokens | Mean latency (s) | Measured cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Two-proposal search | 6/8 | 11 | — | — | — | — | — | $0.0000 |
| Search until stopping | 8/8 | 27 | — | — | — | — | — | $0.0000 |
| `kimi-k3.1-pro` (`bm25`) | **8/8** | **8** | 55,602 | 0 | 1,464 | 1,103 | 24.40 | $0.1258 |
| `kimi-k3.1-pro` (`graph_context`) | **8/8** | **9** | 17,678 | 512 | 1,805 | 1,402 | 9.48 | $0.0525 |
| `kimi-k3.1-pro` (`full`) | **8/8** | **8** | 695,574 | 592 | 1,491 | 1,130 | 26.61 | $1.4050 |
| **Pilot total (25 API calls)** | **24/24 arm-cases** | **25** | **768,854** | **1,104** | **4,760** | **3,635** | **20.09** | **$1.5833** |

On `QuickServiceRestaurant`, `graph_context` initially edited the heating setpoint (`zone_rmse_c = 1.632 °C`) and self-corrected on round 2 using open-week EnergyPlus feedback. On `SmallHotel` (1,027,256 characters), `full` processed **298,291 prompt tokens** and recovered the exact fault on the first proposal in 43.57 s (`215` completion / `169` reasoning tokens, `$0.5987`).

## Transfer check across buildings and weather

Of four prespecified building-climate cells (`Hospital` and `SwimmingPool` × `Chicago` and `Phoenix`), only `SwimmingPool-Chicago` exceeded the observability threshold on both weeks (`0.420 °C` open / `0.463 °C` hidden zone RMSE); all four cells remain in the denominator (`1/4` observable). On `SwimmingPool-Chicago`, both the 1-shot `graph` baseline and `two_proposal_search` **failed**, whereas all three `kimi-k3.1-pro` arms recovered the exact repair on the first proposal (`bm25`: 6,586 prompt / 213 completion tokens, `$0.0153`; `graph_context`: 1,634 prompt / 332 completion tokens, `$0.0066`; `full`: 31,263 prompt / 240 completion tokens, `$0.0649`; transfer total `$0.0868`). [Transfer protocol and results](TRANSFER.md) · [Transfer CSV](kimi-transfer-results.csv)

## Stage-2 structural scaling audit (unknown-zone & coupled faults)

In Stage 1, compact `graph_context` tied `full` at 8/8 (plus 1/1 transfer) because the affected zone name was provided as an oracle hint. Running `unknown_zone_audit.py` across all 10 converted epJSON models quantifies what happens when the affected-zone hint is removed or two faults interact ([unknown-zone-complexity.csv](unknown-zone-complexity.csv)):

| Building | Zones | Thermostats | Known-zone single edits | Unknown-zone single edits | Coupled 2-fault pairs | Full model chars | Graph context chars |
|---|---:|---:|---:|---:|---:|---:|---:|
| Small Office | 6 | 5 | 12 | 60 | 1,770 | 152,853 | 3,308 |
| Full Service Restaurant | 3 | 2 | 16 | 32 | 496 | 98,659 | 3,155 |
| Medium Office | 18 | 15 | 14 | 210 | 21,945 | 265,119 | 5,537 |
| Warehouse | 3 | 3 | 8 | 24 | 276 | 88,784 | 2,443 |
| Quick Service Restaurant | 3 | 2 | 16 | 32 | 496 | 97,370 | 3,148 |
| Stand-alone Retail | 5 | 5 | 4 | 20 | 190 | 117,735 | 2,743 |
| Midrise Apartment | 27 | 27 | 20 | 540 | 145,530 | 553,867 | 8,139 |
| Small Hotel | 67 | 63 | 18 | 1,134 | 642,411 | 1,027,256 | 14,217 |
| Primary School | 25 | 25 | 24 | 600 | 179,700 | 463,871 | 10,151 |
| Large Office | 19 | 16 | 18 | 288 | 41,328 | 325,983 | 6,115 |

Without a zone hint, local graph extraction cannot select the right thermostat object, and exhaustive simulator search scales from dozens to tens or hundreds of thousands of candidates—making full-model context (`kimi-k3.1-pro` 1M window) combined with facility/subsystem telemetry the target experimental regime for Stage 2.

## Repository and outputs

| Path | Contents |
|---|---|
| `simulation.py` | Source manifest, fault definitions, EnergyPlus runner, and held-out verifier |
| `methods.py` | BM25 retrieval, graph baseline, and open-week diagnostic builder |
| `kimi_client.py` | OpenAI-compatible Kimi client, pre-flight token estimator, SQLite ledger, retries |
| `pilot.py` | Paired Stage-1 experiment and JSON/CSV export |
| `transfer.py` | Two-building, two-climate transfer check |
| `search_control.py` | Deterministic simulator-guided classical search baseline |
| `unknown_zone_audit.py` | Structural complexity audit across all 10 epJSON models |
| `test_pilot.py` | Offline unit tests (`python -m unittest -v test_pilot`) |
| `controls.csv`, `search-controls.csv`, `coverage.csv`, `transfer-controls.csv` | Recorded simulator-only controls and context coverage |
| `kimi-pilot-results.csv`, `kimi-transfer-results.csv` | Live `kimi-k3.1-pro` pilot and transfer measurements (`$1.670` total) |
| `unknown-zone-complexity.csv` | Measured Stage-2 search-space growth across all 10 buildings |
| `Research-Plan.pdf`, `REVIEWER_BRIEF.md` | Full 12-week Stage 1–3 research plan, budget math, and reviewer brief |
