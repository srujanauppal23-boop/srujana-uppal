# Capstone 1 — IoT Fleet Fault Agent

Checks edge JSON logs against IRF540N MOSFET and enclosure heat limits, moves `NaN`/malformed rows to quarantine, recovers from missing file paths, and stores AAR rules in ChromaDB.

## Run Baseline
```powershell
uv run python capstone_1_iot/ingest.py
uv run python capstone_1_iot/agent.py --mock-llm
uv run python capstone_1_iot/agent.py
uv run pytest capstone_1_iot/test_tools.py -v
```

## Day 4 Mandatory Extensions (Required for Originality Score)
1. **Expand `data/`**: Add 10+ realistic motor-node telemetry records to `fleet_telemetry.json` (including transient brownout, inductive ringing, and thermal runaway cases) plus 1 new `.md` hardware spec document (e.g., TVS clamp / heatsink derating limits).
2. **Add 2 Custom Registered Tools in `tools.py` (`TOOL_REGISTRY`)** — ideas (define your own spec using C-S-F-V):
   - `compute_mosfet_power_loss(workdir, id_a, rds_ohm, ta_c, r_theta_ja)` — calculate ohmic loss $P = I_d^2 R_{ds(on)}$ and estimated junction temperature $T_j$, guarding negative/NaN inputs.
   - `rank_maintenance_priority(workdir, records)` — classify nodes into `CRITICAL` / `WARNING` / `NOMINAL` with deterministic severity scoring.
3. **Hardening & Custom Unit Tests**: Verify `read_telemetry`, `list_dir`, and `write_report` reject `"NaN"`, `Inf`, wrong root JSON types, and `../../` path escapes with zero unhandled exceptions; add custom tests in `test_tools.py`.
