# When Does Native Context Beat Compact Retrieval in Whole-Building Energy Fault Repair?

A thermostat or loop schedule in EnergyPlus can point to a valid object for the wrong zone or subsystem. EnergyPlus simulates without error, yet electricity, natural gas, and zone temperatures drift silently. We built a deterministic, simulator-verified benchmark on DOE Commercial Reference Buildings (EnergyPlus 22.1.0) to measure when `kimi-k3.1-pro`'s native long context reduces simulator evaluations against compact retrieval (`bm25`, `graph_context`), geometry-stripped whole-building context (`nogeom_hvac`), and classical search. [EnergyPlus source models](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles)

## Live empirical telemetry across 54 `kimi-k3.1-pro` calls ($4.398 actual spend)

- **Stage 1 + Transfer (11 observable cases: all 10/10 Chicago DOE buildings + `SwimmingPool-Chicago` out of 4 screened transfer cells):** All three Kimi arms achieved **11/11 (100%)** held-out recovery (`0.0` NRMSE / `0.0 °C` RMSE) vs **7/11** for 1-shot graph heuristics and **8/11** for two-proposal classical search (`15` proposals; `28` proposals to clear all 10 dev buildings). Total Stage-1 spend: **$2.185** (`bm25`: $0.172 / 11 proposals; `graph_context`: $0.073 / 12 proposals; `full`: $1.940 / 11 proposals, up to 298,291 prompt tokens on `SmallHotel`).
- **Stage 2 Blind-Physics Pilot (`hard_pilot.py`, 6 cases = 4 `anonymized_known_zone` + 2 `unknown_zone_multi_utility`, $2.213 across 20 calls):** Schedules anonymized via SHA-256 (`TEMP_SCH_01..NN`), weekday/weekend split residuals on `Electricity:Facility` + `NaturalGas:Facility`, zone withheld in 2B, static model ordered first for prefix caching:
  - `bm25`: **6/6** (6 proposals, 43,929 prompt / 1,685 output / 1,420 reasoning, **$0.105**)
  - `nogeom_hvac`: **6/6** (7 proposals, 428,853 prompt / 25,872 cached / 3,440 output / 3,134 reasoning, **$0.846**)
  - `full`: **6/6** (7 proposals, 664,339 prompt / 53,968 cached / 3,153 output / 2,847 reasoning, **$1.263**)

Three critical insights from live data guide Stage 2: (1) Static-prefix ordering + multi-turn history raised round-2 cache hits from `0.14%` (Stage 1) to **96.75% (`nogeom_hvac_2`)** and **96.93% (`full_2`)** on `FullServiceRestaurant` (`unknown_zone_multi_utility`), where round-2 diagnosis used `1,667` / `1,282` reasoning tokens for just `$0.024` / `$0.021`. (2) `nogeom_hvac` matched `full` at **33% lower cost** (`$0.846` vs `$1.263`). (3) `bm25` still cleared 2–3-thermostat unknown-zone buildings; full Stage 2 tests **15–67-zone unknown-zone & coupled 2-fault cases** (up to 63 thermostats and 637,875 valid 2-fault pairs in `SmallHotel`), committing to report negative results honestly if `nogeom_hvac` or compact retrieval suffices.

## Grounded 12-week bottom-up credit budget ($757.00 total)

Computed strictly bottom-up from measured token sizes across the 16 DOE models (mean large-building cohort `~210k` full, `~130k` `nogeom_hvac`, `~35k` hierarchical, `~8k` BM25 = `383k` round-1 prompt tokens across 4 arms), observed **95%+** multi-turn cache hits, and `750–900` output tokens/call at `kimi-k3.1-pro` rates (`$2.00/1M` uncached, `$0.20/1M` cached, `$10.00/1M` output):

| Milestone | Scope & Bottom-Up Formula | Calls | Uncached In | Cached In | Output | Credits |
|---|---|---:|---:|---:|---:|---:|
| **M1 (W1–3)** | 30 cases × 3 reps × 3 efforts (`low`/`high`/`max`) × 2 arms (`nogeom`, `full`), 2 rounds | 1,080 | 96.0M ($192.00) | 87.0M ($17.40) | 0.81M ($8.10) | **$217.50** |
| **M2 (W4–8)** | 120 obs. unknown-zone/coupled cases (16 DOE × 3 climates) × 3 reps × 4 arms, avg 3 rounds | 4,320 | 150.5M ($301.00) | 260.0M ($52.00) | 3.90M ($39.00) | **$392.00** |
| **M3 (W9–12)** | 45 unseen building/climate holdouts × 3 reps × 4 arms, avg 3 rounds | 1,620 | 56.5M ($113.00) | 97.5M ($19.50) | 1.50M ($15.00) | **$147.50** |
| **Total** | **12-week Stage 1–3 benchmark (753.7M tokens)** | **7,020** | **303.0M ($606.00)** | **444.5M ($88.90)** | **6.21M ($62.10)** | **$757.00** |

Deliverables: MIT-licensed public repository with complete multi-turn diagnostic trajectories and JSON/CSV logs (`kimi-pilot-results.csv`, `kimi-transfer-calls.csv`, `kimi-stage2-pilot-results.csv`), an arXiv preprint acknowledging *Kimi for Science*, and a structured taxonomy of building-physics failure modes across reasoning-effort and context regimes. [Research Plan PDF](Research-Plan.pdf)
