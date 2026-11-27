# Recovering Silent Schedule Faults in Building Energy Models

This pilot tests whether a long-context language model can repair a valid but incorrect thermostat reference in a commercial building simulation. The endpoint is recovery of hourly electricity demand and zone temperature during a held-out weather interval. Controls use the physical simulator only. Kimi measurements are pending.

## Experimental design

```mermaid
flowchart LR
  A[Pinned reference building] --> B[Redirect one schedule reference]
  A --> V[Private reference traces]
  B --> G[Graph baseline]
  B --> R[BM25 or full model context]
  V --> D[Open-week residuals]
  D --> R
  R --> P[First JSON patch]
  P --> S[Open-week EnergyPlus simulation]
  S --> Q[Second JSON patch]
  G --> H[Held-out EnergyPlus simulation]
  P --> H
  Q --> H
  V --> H
```

The loader retrieves Chicago reference-building IDFs and the Chicago O'Hare TMY3 weather file from EnergyPlus commit `ed759b17eef57ce5c55f8963e4b4e209f405158e`. Git blob digests are checked before conversion to epJSON. Each example changes one heating or cooling schedule reference to a different, existing temperature schedule. The faults are constructed interventions in public building models. The protocol supplies the affected zone, which makes this a repair task with coarse localization. [Input collection](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/testfiles) · [Weather data](https://github.com/NatLabRockies/EnergyPlus/tree/v22.1.0/weather)

- **Controls.** The damaged model must fail and the exact inverse patch must pass. The graph baseline follows the affected zone's thermostat reference and ranks substitutions by excess frequency among peer thermostats for the same heating or cooling field. An unchanged reference is allowed.
- **Paired experiment.** Both arms use `kimi-k3.1-pro`, high reasoning effort, a 4,000-token completion limit, the same affected zone and hourly residual summary. The short arm indexes object records with BM25 and a 24,000-character evidence cap. The tokenizer enforces 12,000 prompt tokens for the first proposal and 16,000 for the revision. The full arm supplies all non-reporting model objects. Each arm produces one proposal, then one revision from the same faulty starting state. The revision is a fresh request containing the previous proposal and open-week feedback. No local files, network tools, source manifest, inverse patch, or hidden traces are available to the model.
- **Verifier.** The open period is days 8–14 and the hidden period is days 22–28 in January for heating faults or July for cooling faults. Each seven-day simulation starts on a Monday under the same weather and sizing rules for all methods. EnergyPlus supplies hourly facility electricity in joules and mean air temperature in the affected zone. The verifier converts joules per hour to watts, checks all 168 timestamp pairs, normalizes power RMSE by peak reference power, and requires both power NRMSE ≤ 0.01 and zone-temperature RMSE ≤ 0.2 °C.
- **Interpretation.** Compare first-pass and revised success within each arm, then compare the arms on the same cases. Report the discordant cases and cost. Eight buildings give a feasibility estimate. Public models, repeated thermostat names and known affected zones can make a local repair sufficient. The benchmark does not establish a requirement for a million-token window or generalization to occupied buildings. The hidden week is withheld from the API; its dates and the source models are public.

## Run

Python 3.10+ and EnergyPlus 22.1.0 are required. On Windows x64, the launcher can fetch the pinned 188 MB portable release into `runs/toolchain`. It uses an existing executable when supplied with `-EnergyPlus`. Run the following from the repository directory.

```powershell
# Simulator controls, without credentials or API charges.
.\run-windows.ps1 -Mode controls -Cases 8

# Paid paired pilot. Enter the international Kimi API key at the hidden prompt.
.\run-windows.ps1 -Mode kimi -Cases 8
```

On Linux or macOS, install the platform-specific [EnergyPlus 22.1.0 release](https://github.com/NatLabRockies/EnergyPlus/releases/tag/v22.1.0) and make its executable available on PATH. Windows was used for the simulator checks reported below.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python pilot.py controls --energyplus "$(command -v energyplus)" --cases 8
# With MOONSHOT_API_KEY set in the local environment:
python pilot.py kimi --energyplus "$(command -v energyplus)" --cases 8 --budget-usd 10
```

The default cohort is cases 1–8. Select 5–10 with `--cases`. Rows 9–10 are a prespecified extension. The local API client requests an official prompt-token estimate before each completion. SQLite records a cost reservation before dispatch and replaces it with a usage-based estimate after completion. The $10 guard uses international rates, a five-minute cache TTL, no tax, and a 256-token estimation margin. Actual account billing is authoritative. Rate-limit responses trigger bounded retries. An ambiguous transport failure leaves its reservation unresolved; inspect the account ledger before repeating that call. Reusing the same work directory replays completed requests without charging again. Use one runner per work directory. [Kimi API](https://platform.kimi.ai/docs/get-your-api-key) · [Pricing](https://platform.kimi.ai/docs/pricing/chat)

## Pilot measurements

The control columns are measured on the hidden week with EnergyPlus 22.1.0. A check denotes that both physical thresholds passed. Blank Kimi entries denote unmeasured outcomes. The inverse control reconstructs the reference input and can reuse its cached simulation.

| Building | Damaged zone RMSE (°C) | Graph | BM25 first | BM25 revised | Full first | Full revised |
|---|---:|:---:|:---:|:---:|:---:|:---:|
| Small Office | 3.435 | ✓ | — | — | — | — |
| Full Service Restaurant | 1.847 | × | — | — | — | — |
| Medium Office | 4.084 | ✓ | — | — | — | — |
| Warehouse | 7.595 | × | — | — | — | — |
| Quick Service Restaurant | 1.632 | × | — | — | — | — |
| Stand-alone Retail | 2.713 | ✓ | — | — | — | — |
| Midrise Apartment | 2.007 | ✓ | — | — | — | — |
| Small Hotel | 3.203 | ✓ | — | — | — | — |
| Primary School | 2.220 | ✓ | — | — | — | — |
| Large Office | 3.066 | ✓ | — | — | — | — |

The first eight cases yielded 0/8 damaged, 8/8 inverse-control and 5/8 graph passes. Report model performance against this 5/8 baseline. The 10-case extension yielded 0/10, 10/10 and 7/10 respectively.

## Repository and outputs

| Path | Contents |
|---|---|
| `simulation.py` | Source manifest, fault definitions, simulator and verifier |
| `methods.py` | BM25 retrieval, graph baseline and public-week diagnostics |
| `kimi_client.py` | OpenAI-compatible Kimi client, usage records, retries and reservations |
| `pilot.py` | Paired experiment and JSON/CSV export |
| `requirements.txt`, `run-windows.ps1` | Pinned client dependencies and Windows entry point |
| `controls.csv` | Recorded simulator-only control measurements |

Kimi runs produce `runs/kimi/results.json` and `runs/kimi/results.csv`. JSON retains the complete provider usage object. CSV includes case, arm and round, request ID, returned model ID, patch, prompt and completion tokens, cached and cache-write counts if reported, estimated USD, latency, stop reason, power NRMSE, zone RMSE and pass status. Invalid model outputs count as failures. Results are exported after each completed building; compare the planned and completed case counts before reporting. The local SQLite ledger also preserves completed calls from an interrupted case.
