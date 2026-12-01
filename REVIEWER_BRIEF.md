# When Does Full Model Context Beat Compact Retrieval in Building Energy Fault Repair?

A thermostat or plant schedule in EnergyPlus can point to a valid object for the wrong zone or subsystem. EnergyPlus simulates without warning, yet building electricity demand and indoor temperatures drift. We built a deterministic, simulator-verified benchmark on public DOE commercial building models and EnergyPlus 22.1.0 to measure when `kimi-k3.1-pro`'s 1M-token context reduces simulator evaluations compared with compact retrieval (`bm25`, `graph_context`) and classical search. [EnergyPlus source models](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles)

## Measured Stage-1 pilot (`kimi-k3.1-pro` vs classical controls)

Each repair candidate receives hourly open-week residuals (days 8–14) and is scored on an unseen weather week (days 22–28). Passing requires all 168 aligned timestamps with electricity NRMSE ≤ 1% of peak reference power and affected-zone temperature RMSE ≤ 0.2 °C. Across 8 Chicago development models plus 1 observable transfer case (`SwimmingPool-Chicago` out of 4 screened building-climate cells), **all three `kimi-k3.1-pro` arms achieved 9/9 (100%) held-out recovery** (`0.0` NRMSE / `0.0 °C` RMSE) for **$1.670 total** across 28 API calls:

| Method | Dev (8) | Transfer (1/4 obs.) | Combined (9 obs.) | Total proposals | Prompt tokens | Output (Reasoning) | Measured USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| Damaged input | 0/8 | 0/1 | 0/9 | — | — | — | $0.000 |
| Peer-frequency graph (1-shot) | 5/8 | 0/1 | 5/9 | 9 | — | — | $0.000 |
| Classical search (≤2 proposals) | 6/8 | 0/1 | 6/9 | 13 | — | — | $0.000 |
| `kimi-k3.1-pro` (`bm25`) | **8/8** | **1/1** | **9/9** | 9 | 62,188 | 1,677 (1,272) | $0.141 |
| `kimi-k3.1-pro` (`graph_context`) | **8/8** | **1/1** | **9/9** | 10 | 19,312 | 2,137 (1,690) | $0.059 |
| `kimi-k3.1-pro` (`full`, up to 298k tok) | **8/8** | **1/1** | **9/9** | 9 | 726,837 | 1,731 (1,326) | $1.470 |

Key finding: when the broken zone is given as a hint (Stage 1), `graph_context` (2.4k–14.2k chars) matches `full` context (up to 1.03M chars / 298k prompt tokens on `SmallHotel`) at 25× lower API cost. Even on `SwimmingPool-Chicago`, where classical two-proposal search failed, all three `kimi-k3.1-pro` arms succeeded on the first proposal.

## Why Stage 2 requires 1M context (unknown-zone & coupled faults)

Using `unknown_zone_audit.py` on all 10 converted DOE models (`unknown-zone-complexity.csv`), removing the affected-zone hint expands the legal edit space from 4–24 single edits to **20–1,134** single edits and up to **642,411** coupled two-fault pairs (`SmallHotel`, 67 zones, 63 thermostats, 1,027,256 chars; `PrimarySchool`: 600 / 179,700; `MidriseApartment`: 540 / 145,530). Compact `graph_context` cannot select a target without reading the whole building graph, and exhaustive simulation is computationally prohibitive. Stage 2 evaluates `kimi-k3.1-pro` (`full` 1M context with prefix caching vs hierarchical summary, BM25 RAG, and iterative retrieval) on unknown-zone and coupled multi-zone faults.

## 12-week grounded credit plan ($3,590.00 total)

Anchored to live `kimi-k3.1-pro` pricing (`$2.00/1M` input, `$0.20/1M` cached input, `$10.00/1M` output incl. reasoning; `max_completion_tokens=12,000`) and observed pilot token ratios ([Kimi pricing](https://platform.kimi.ai/docs/pricing/chat)):

| Stage | Scope | Uncached In | Cached In | Output (incl. reasoning) | Credits (USD) |
|---|---|---:|---:|---:|---:|
| **Weeks 1–3 (Milestone 1)** | Stage 1 calibration, observability screen & `reasoning_effort` ablation (30 cases × 3 reps × 4 configs) | 160M | 80M | 6.4M | **$400.00** |
| **Weeks 4–8 (Milestone 2)** | Stage 2 unknown-zone & coupled multi-zone HVAC benchmark (120 observable cases × 3 reps × 4 context arms, ≤4 rounds) | 1,050M | 750M | 45.0M | **$2,700.00** |
| **Weeks 9–12 (Milestone 3)** | Unseen building/climate holdout (45 cases × 3 reps), reproducibility & failure-mode stress tests | 180M | 150M | 10.0M | **$490.00** |
| **Total (12 weeks)** | **Stage 1–3 complete benchmark** | **1,390M** | **980M** | **61.4M** | **$3,590.00** |

Deliverables: public GitHub repository with frozen manifests, verifier, and all JSON/CSV telemetry; an arXiv preprint acknowledging Kimi for Science; and a structured technical report for Moonshot AI engineering documenting reasoning-token overhead, context-caching behavior, and long-context failure modes. [Research Plan PDF](Research-Plan.pdf) · [Pilot CSV](kimi-pilot-results.csv) · [Transfer CSV](kimi-transfer-results.csv)
