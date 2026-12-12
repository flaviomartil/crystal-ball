# Crystal Ball Worked Examples

## Example 1: Strict As-Of Forecast with Sealed Receipt
Input command:
```bash
crystal forecast --demo --deadline 72 --format json
```
Key output fields:
- `receipt.receipt_id`: Deterministic SHA-256-prefixed receipt ID (`rcpt-...`)
- `receipt.leaks_prevented`: Count of events with `recorded_at > forecast_origin` blocked from feature construction
- `receipt.storm_windows`: Predicted stage contention windows (`in_review` concurrency > capacity)
- `receipt.project_p10_hours`, `project_p50_hours`, `project_p80_hours`, `project_p90_hours`

## Example 2: Rolling-Origin Calibration Autopsy
Input command:
```bash
crystal calibrate --demo --format markdown
```
Outputs MAE, baseline MAE, pinball losses (`p10`, `p50`, `p80`, `p90`), 80% & 90% interval coverage, Brier score, and whether automatic empirical baseline fallback triggered.

## Example 3: MCP JSON-RPC 2.0 Tool Call
```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"crystal_forecast","arguments":{"demo":true,"deadline_hours":72}}}
```
