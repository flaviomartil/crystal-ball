---
name: crystal
description: Forecast the problem before it becomes today's problem. Strict as-of sprint & DAG forecaster with Kaplan-Meier right-censored survival, sealed receipts, resource storm detection, and rolling-origin calibration.
---

# Crystal Ball (`/crystal`)

Use Crystal Ball whenever you need honest, leakage-free project completion forecasts, right-censored duration estimates for stuck tasks, resource storm warnings, or rolling-origin calibration autopsies.

## Quick Commands

```bash
# Check runtime & store readiness
crystal --no-color doctor

# Run the built-in sprint demo (sealed receipt + review-queue storm + rolling backtest)
crystal demo

# Export dark-mode Fan-Chart & Calibration Dossier
crystal demo --format html --output dossier.html

# Inspect strict as-of snapshot (zero look-ahead leakage)
crystal inspect --demo

# Run rolling-origin calibration autopsy
crystal calibrate --demo

# Start stdio MCP 2026 JSON-RPC 2.0 server
crystal mcp
```

## Core Guarantees
1. **Strict As-Of Temporal Hygiene**: Only events with `recorded_at <= forecast_origin` enter feature extraction (`leaks_prevented` counts blocked future events).
2. **Right-Censored Survival**: Still-running tasks contribute censoring time to the Kaplan-Meier survival curve instead of being dropped.
3. **Sealed Receipts & Honest Fallback**: Every forecast seals a deterministic SHA-256 `receipt_digest` before outcomes arrive and falls back to empirical baselines when calibration drifts.
