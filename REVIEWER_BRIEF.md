# Can model context reduce the search cost of repairing building energy simulations?

A thermostat can reference a valid schedule for the wrong zone. EnergyPlus will run, yet its predicted demand and temperature can be wrong. We study how much model context is needed to recover the physical response when the affected zone is known. Each case redirects one existing schedule reference in a public commercial building model. The target is the intact simulation under Chicago weather. [EnergyPlus source models](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles)

## Measured feasibility

Each candidate receives diagnostics from one week. A separate week supplies the final score. A repair passes when hourly facility-power RMSE is at most 1% of peak reference power and affected-zone temperature RMSE is at most 0.2 °C across 168 hours. All eight damaged models failed, and restoring the original reference recovered all eight.

| Classical method | Buildings recovered | Open-week proposals across eight buildings |
|---|---:|---:|
| Most frequent schedule among peer thermostats | 5/8 | One candidate per building |
| Graph-ranked search, at most two proposals per building | 6/8 | 11 |
| Same search continued until its stopping rule | 8/8 | 27 |

The warehouse required nine proposals and the full-service restaurant eleven. These cases were identified during development. Proposal counts measure candidate evaluations, including cache hits. [Control measurements](controls.csv) · [Search measurements](search-controls.csv)

## Prospective Kimi experiment

Three arms use the same Kimi K3.1 Pro model, affected zone, simulator feedback, output allowance and two-proposal limit. BM25 retrieves text fragments. The graph-context arm retrieves linked model objects. The full-context arm receives the complete set of non-reporting model objects. The primary endpoint is paired held-out recovery after selecting a candidate by open-week residuals. Secondary outcomes include actual proposals, billed tokens, API cost and elapsed time. All three Kimi arms await measurement.

We froze two new building types and tested their interventions with Chicago and Phoenix weather before any Kimi calls. One of four combinations exceeded the observability thresholds on both weeks. We retain all four combinations in the denominator. [Transfer measurements](transfer-controls.csv) The eight development buildings establish feasibility. We will advance the full-context workflow only if the confirmation cohort shows improved recovery at the matched proposal limit, or equivalent recovery with fewer simulator evaluations. We will report the paired outcomes, including losses against retrieval and classical search.

## Credits and outputs

For one building and one repeat, the planning allowances across the first proposal and revision are 28,000 input tokens for BM25, 28,000 for graph context and 328,000 for full context. Six completions at 4,000 tokens each add 24,000 output tokens. At $2 per million input tokens and $10 per million output tokens, the estimate is **$1.008 per building-repeat** before tax and cache discounts. The grant estimate is the number of building-repeats multiplied by this unit cost. We will replace the allowances with observed usage after the pilot. [Kimi inference pricing](https://platform.kimi.ai/docs/pricing/chat)

| Stage | Building-repeats | Estimated credits |
|---|---:|---:|
| Weeks 1–2. Validate retrieval, feedback and accounting | 24 | $24.19 |
| Weeks 3–8. Evaluate 120 fault cases with three repeats | 360 | $362.88 |
| Weeks 9–12. Reproduce selected cases for release | 16 | $16.13 |
| **Total** | **400** | **$403.20** |

The release will include a public GitHub repository with the frozen manifest, verifier and paired results, an arXiv preprint acknowledging Kimi for Science, and a technical report for Moonshot engineering documenting reproducible failure cases, measured token costs and the conditions under which shorter context suffices.

## Related work

Prior studies generated and debugged EnergyPlus inputs with language models, exposed editing and simulation tools to agents, and modeled thermostat and setback faults by modifying schedules. Our experiment asks whether context selection reduces the number of candidate edits required to recover a withheld week of electricity demand and zone temperature after a valid schedule reference is misassigned. [Zhang et al.](https://doi.org/10.1016/j.enbuild.2024.115116) · [Li et al.](https://doi.org/10.1016/j.softx.2025.102367) · [Kim et al.](https://doi.org/10.3390/buildings9110233)
