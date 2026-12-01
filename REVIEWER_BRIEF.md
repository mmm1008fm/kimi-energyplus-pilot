# When Does Native Long-Context Reasoning Beat Compact Retrieval in Building Energy Fault Repair?

A thermostat or plant/loop controller in EnergyPlus can point to a valid schedule for the wrong zone or subsystem. EnergyPlus simulates without error, yet electricity demand, natural gas use, and indoor temperatures diverge silently. Using DOE Commercial Reference Buildings (EnergyPlus 22.1.0), we benchmark when `kimi-k3.1-pro` (1M context) outperforms chunked RAG (`bm25`), local `graph_context`, `hierarchical_summary`, `nogeom_hvac`, and classical search. [EnergyPlus source models](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles)

## Live empirical telemetry across 78 `kimi-k3.1-pro` calls ($7.734 actual spend)

- **Stage 1 + Transfer (11 distinct observable cases: 10/10 Chicago DOE models + 1/4 observable `SwimmingPool-Chicago`):** All three Kimi arms achieved **11/11 (100%)** (`bm25`: $0.172; `graph_context`: $0.073; `full`: $1.940; total **$2.185**) vs **7/11** for 1-shot graph heuristics and **8/11** for two-proposal search (`15` proposals; `28` proposals to clear all 10 dev models).
- **Stage 2A/2B (`hard_pilot.py`, 6 anonymized/unknown-zone cases, `$2.213`):** All three arms scored **6/6 (100%)** (`bm25`: $0.105, `nogeom_hvac`: $0.846, `full`: $1.263), while `$0` `classical_search_r3` cleared **4/4** known-zone 2A cases in 1 proposal. Multi-turn >25k-token prompts triggered **96.75%–96.93%** Round-2 prefix caching on `FullServiceRestaurant` (`$0.024` / `$0.021`).
- **Stage 2C Coupled 2-Fault Plant/Loop Pilot (`coupled_pilot.py`, 4 large 19–55-zone models up to 872k chars, `$3.271`):** Corrupted two `SetpointManager:Scheduled` objects sharing a unique loop (`0` peers, anonymized schedules, no object hint) where fair `bm25` captures `0/10`–`0/18` temperature schedules:
  - `classical_search_r3`: **0/4 (0%)** in 12 proposals ($0.000)
  - `bm25` (fair 24k RAG): **2/4 (50%)** in 9 proposals, burning **64,279 output (63,741 reasoning) tokens** ($0.762; failed `PrimarySchool` with 12k truncation and `Hospital`)
  - `hierarchical_summary`: **4/4 (100%)** in 4 proposals ($0.125 — **6.1x cheaper than failing `bm25`**)
  - `nogeom_hvac`: **4/4 (100%)** in 4 proposals ($0.949)
  - `full` (up to 255k tokens): **4/4 (100%)** in 4 proposals ($1.435)
- **Effort Calibration (`effort_calibration.py`, `$0.065`):** On `LargeOffice` (`hierarchical_summary`), `low`, `high`, and `max` all passed Round 1 (`183` / `120` reas. in 8.6s; `352` / `289` reas. in 14.4s; `1,800` / `1,711` reas. in 79.7s).

## Grounded 12-week bottom-up credit budget ($995.64 total)

Anchored to Stage-2C telemetry (320k R1 tokens summed across 4 arms; up to 255k `full`, 153k `nogeom_hvac`, 16k `hierarchical_summary`, 8k `bm25`), conservative **75%** R2–R3 prefix caching, **1,500–2,000** output tokens/call (reflecting measured `max` effort `1,800` and coupled multi-round tails), explicit M3 stress-test calls, and a **+20% cache-TTL/tail contingency** at `kimi-k3.1-pro` rates (`$2.00/1M` uncached, `$0.20/1M` cached, `$10.00/1M` output):

| Milestone | Bottom-Up Scope | Calls | Uncached In | Cached In | Output | Credits |
|---|---|---:|---:|---:|---:|---:|
| **M1 (W1–3)** | 30 cases x 3 reps x 3 efforts x 2 arms (`nogeom`+`full`), 1.5 avg rounds | 810 | 92.0M ($184.00) | 30.5M ($6.10) | 1.22M ($12.20) | **$202.30** |
| **M2 (W4–8)** | 120 coupled/unknown-obj. cases x 3 reps x 4 arms, 2.5 avg rounds | 3,600 | 161.0M ($322.00) | 130.0M ($26.00) | 7.20M ($72.00) | **$420.00** |
| **M3 (W9–12)** | 45 holdouts x 3 reps x 4 arms (1,350) + 150 repro/stress calls | 1,500 | 83.0M ($166.00) | 57.0M ($11.40) | 3.00M ($30.00) | **$207.40** |
| **Contingency** | +20% buffer for slow-simulation cache-TTL misses & 12k tails | — | — | — | — | **$165.94** |
| **Total** | **5,910 calls (564.92M tokens + contingency; Tranche 1: $240)** | **5,910** | **336.0M ($672.00)** | **217.5M ($43.50)** | **11.42M ($114.20)** | **$995.64** |

Deliverables: MIT-licensed anti-memorization benchmark mapping the exact Pareto frontier across `bm25`, `hierarchical_summary`, `nogeom_hvac`, and lossless `full` context for unlisted HVAC classes; verified multi-turn trajectory corpus; and an arXiv preprint acknowledging *Kimi for Science*. [Research Plan PDF](Research-Plan.pdf)
