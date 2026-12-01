# When Does Native Long-Context Reasoning Beat Compact Retrieval in Building Energy Fault Repair?

A thermostat, plant/loop controller, economizer, or envelope construction reference in EnergyPlus can point to a wrong object or schedule while still passing input-syntax checks—silently distorting building electricity, natural gas, and indoor zone temperatures. Using **16 pinned DOE Commercial Reference Buildings** and **3 TMY3 climates** (EnergyPlus 22.1.0), we empirically map when native 1M-context reasoning (`kimi-k3.1-pro`) beats compact retrieval (`bm25` / `bm25_50k`), local `graph_context`, schema-whitelisted `hierarchical_summary`, geometry-stripped `nogeom_hvac`, and fair classical search. [EnergyPlus source models](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles) · [Research Plan PDF](Research-Plan.pdf)

## Live empirical telemetry: 92 evaluated `kimi-k3.1-pro` calls across 6 CSVs ($9.585 spend; 93 SQLite ledger calls, $9.669 total)

- **Stage 1 + Transfer (11 distinct observable cases: 10/10 Chicago DOE models + 1/4 observable `SwimmingPool-Chicago`, `$2.185`):** All three Kimi arms achieved **11/11 (100%)** (`bm25`: `$0.172`; `graph_context`: `$0.073`; `full`: `$1.940`) vs **7/11** for 1-shot graph heuristics and **8/11** for two-proposal search (`15` proposals; `28` proposals to clear all 10 dev models).
- **Stage 2A/2B (`hard_pilot.py`, 6 anonymized/unknown-zone cases, `$2.213`):** All three arms scored **6/6 (100%)** (`bm25`: `$0.105`, `nogeom_hvac`: `$0.846`, `full`: `$1.263`), while `$0` `classical_search_r3` cleared **4/4** known-zone 2A cases in 1 proposal. Multi-turn >25k-token prompts triggered **96.75%–96.93%** Round-2 prefix caching on `FullServiceRestaurant`.
- **Stage 2C Coupled 2-Fault Plant/Loop Pilot (`coupled_pilot.py`, 4 large 19–55-zone models up to 872k chars, `$3.271`):** Corrupted two `SetpointManager:Scheduled` objects sharing a unique plant loop (`0` peers, anonymized schedules, no hint):
  - `classical_search_r3` / fair `classical_search_v2` (2-edit + orphan-first, `stage2c-fair-controls.csv`): **`0/4` at matched 3-proposal budget (`pass_at_3`)**; `classical_search_v2` requires `5, 7, 7, 5` (`24` total) proposals to solve `4/4`.
  - `bm25` (fair 24k RAG): **2/4 (50%)** in 9 proposals, burning **64,279 output (63,741 reasoning) tokens** (`$0.762`; failed `PrimarySchool` with 12k truncation and `Hospital`).
  - `hierarchical_summary` (7k–16k tok): **4/4 (100%)** (`$0.125`, **6.1x cheaper than failing `bm25`**; `max_zone_rmse_c = 0.0 °C`).
  - `nogeom_hvac` (62k–153k tok) & `full` (92k–255k tok): **4/4 (100%)** (`$0.949` and `$1.435`; `0.0 °C` `max_zone_rmse_c`). Note: 5 Stage-2C CSV rows (4 `LargeOffice` + 1 `PrimarySchool bm25_1`) show `new_completions=0` from clean SQLite replay.
- **Stage 2D Unlisted-HVAC & Geometry/Envelope 3-Tier Crossover (`crossover_pilot.py`, 3 fully pseudonymized cases, 1-shot matched budget, `$1.482`):** With `Building`, `Schedule:Compact`, `Construction`, and `Material` IDs SHA-256 pseudonymized (`BLDG_XX`, `SCH_XX`, `CONSTR_XX`, `MAT_XX`) and all-conditioned-zone `max_zone_rmse_c <= 0.2 °C` verification (3 of 4 defined `CROSSOVER_CASES` run live within the self-funded `$10` pilot balance; `D4_LargeOffice_Roof` retained as an offline-verified M2 template):
  - `classical_search_r1` (`crossover-controls.csv`): **`0/3 (0%)`** at matched 1-proposal budget (takes `7`, `2`, `2` proposals to solve).
  - `hierarchical_summary`: **`0/3 (0%)`**, hitting 12,000-token `length` truncation on all 3 calls (**`36,000` output / `35,991` reasoning tokens, `$0.386`**).
  - `bm25_50k` (`$0.164`) & `nogeom_hvac` (`$0.443`): **`2/3 (66.7%)`** (solved `D1` `Coil:Cooling:Water` & `D2` `Controller:OutdoorAir`, failed `D3` `BuildingSurface:Detailed` roof).
  - `full` (lossless epJSON): **`3/3 (100%, $0.488)`** — sole winner on `D3` (`0.0 °C` `max_zone_rmse_c`), using **`4,312` output (`4,171` reasoning) tokens (`8.6x` fewer reasoning tokens than `hierarchical_summary`)**.
- **Dual-Regime `reasoning_effort` Calibration (`kimi-effort-calibration.csv`, `$0.435` unique):** Both 7k `LargeOffice hierarchical_summary` (`120`/`289`/`1,711` reas. tok; `$0.016`/`$0.018`/`$0.032`) and 76.6k `D3_MediumOffice_Roof full` (`348`/`1,508`/`5,891` reas. tok; `24.0s`/`80.5s`/`269.3s`; `$0.157`/`$0.169`/`$0.212`, reusing `D3 full high` from Stage 2D) achieved `0.0 °C` `max_zone_rmse_c` (**16.9x** reasoning-token spread).
- **16-Model & 3-Climate Audit (`unknown-zone-complexity.csv`, `climate-observability.csv`):** All 16 DOE models fit cleanly `< 1M` tokens (max `OutPatient` ~363k tok), while **11/16 yield 0% temp-schedule coverage even at `bm25_50k`**. **8/9** Stage-2D faults pass 3-climate observability (`Phoenix OAEcon` excluded at `0.00679` NRMSE). Suite has **18/18** offline unit tests passing (`test_pilot.py`).

## Grounded 12-week bottom-up credit budget ($1,062.68 total)

Grounded in `kimi-k3.1-pro` pricing (`$2.00/1M` uncached, `$0.20/1M` cached, `$10.00/1M` output), measured prompt sizes (`16k` `bm25_50k`, `11k` `hier`, `115k` `nogeom`, `175k` `full`), compact vs large R2+ caching (`25%` compact `bm25_50k`/`hier` vs `75%` large arms), and `2,000` output tokens/call (enforced in M2 via an early-abort gate on Round-1 12k-token truncation):

| Milestone | Bottom-Up Scope | Calls | Uncached In | Cached In | Output | Credits |
|---|---|---:|---:|---:|---:|---:|
| **M1 (W1–3)** | 30 cases x 3 reps x 3 efforts x 3 arms (`hier`, `nogeom`, `full`), 1.5 avg rounds | 1,215 | 92.2M ($184.40) | 29.7M ($5.94) | 2.43M ($24.30) | **$214.64** |
| **M2 (W4–8)** | 120 coupled & unlisted/envelope cases x 3 reps x 4 arms, 2.5 avg rounds | 3,600 | 165.0M ($330.00) | 121.5M ($24.30) | 7.20M ($72.00) | **$426.30** |
| **M3 (W9–12)** | 45 holdouts x 3 reps x 4 arms (1,350) + 150 repro/stress calls | 1,500 | 84.0M ($168.00) | 56.0M ($11.20) | 3.00M ($30.00) | **$209.20** |
| **Contingency** | +25% buffer for 50% cache-TTL eviction & 4k–12k reasoning tails | — | — | — | — | **$212.54** |
| **Total** | **6,315 calls ($850.14 base + 25% contingency; Tranche 1: $260)** | **6,315** | **341.2M ($682.40)** | **207.2M ($41.44)** | **12.63M ($126.30)** | **$1,062.68** |
