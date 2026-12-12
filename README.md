<p align="center">
  <img src="assets/logo.png" width="220" alt="Crystal Ball logo" />
</p>

<h1 align="center">Crystal Ball</h1>

<p align="center"><em>Forecast the problem before it becomes today's problem.</em></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <a href="https://github.com/himanshu5trpth/crystal-ball/releases"><img src="https://img.shields.io/badge/version-0.1.0-indigo.svg" alt="Version 0.1.0" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://github.com/himanshu5trpth/crystal-ball/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/platforms-Claude%20%7C%20Antigravity%20%7C%20Codex-gold.svg" alt="Supported Platforms" />
  <img src="https://img.shields.io/badge/python-3.11%2B%20stdlib-green.svg" alt="Python 3.11+ stdlib" />
</p>

Crystal Ball is a neurosymbolic as-of project forecaster and calibration engine. It builds strict `recorded_at <= forecast_origin` snapshots with zero look-ahead leakage, models still-running tasks using Kaplan-Meier right-censored survival curves, propagates uncertainty across your dependency DAG, seals SHA-256 forecast receipts before outcomes arrive, and falls back to empirical baselines automatically when rolling-origin calibration drifts.

## Why it matters and who benefits

Most sprint forecasts lie by accident. Teams either compute estimates from future edits that did not exist at forecast time, or they drop stuck in-progress tasks because those tasks have not finished yet. Both mistakes hide bottlenecks until the deadline is already on fire.

- **Engineering leads and maintainers**: spot review-queue storms and critical-path slips days before they hit.
- **Researchers and ML engineers**: inspect strict as-of feature hygiene, Kaplan-Meier survival curves, pinball loss, 80%/90% coverage, and Brier scores in one reproducible run.
- **Students and solo builders**: run a zero-dependency Python 3.11+ tool from terminal, slash command (`/crystal`), or stdio MCP server.

## How it works

![Crystal Ball quick overview](assets/overview.png)

## See it run

![Crystal Ball terminal and HTML Dossier walkthrough](assets/demo.gif)

Full terminal output from the demo run is saved in [assets/demo-transcript.txt](assets/demo-transcript.txt).

## Platform packages

| Platform | Discovery File | Entrypoint |
|---|---|---|
| **Claude Code** | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `skills/crystal/SKILL.md` | `/crystal` or `crystal` |
| **Antigravity** | `.agents/plugins/marketplace.json`, `plugin.json`, `skills/crystal/SKILL.md` | `/crystal` or MCP stdio |
| **ChatGPT / Codex** | `plugin.json`, `skills/crystal-ball/SKILL.md` | `crystal` CLI or MCP stdio |
| **CLI / Direct ZIP** | `crystal`, `crystal.cmd`, `crystal-ball/SKILL.md` | `./crystal --help` |

## Install

### Claude Code
```bash
claude plugin marketplace add https://github.com/himanshu5trpth/crystal-ball
claude plugin install crystal-ball@crystal-ball-marketplace
```

### Antigravity
```bash
git clone https://github.com/himanshu5trpth/crystal-ball.git
cd crystal-ball
./crystal install-host antigravity
```

### ChatGPT / Codex
```bash
git clone https://github.com/himanshu5trpth/crystal-ball.git
cd crystal-ball
./crystal install-host codex
```

### Local pip or direct ZIP
```bash
pip install git+https://github.com/himanshu5trpth/crystal-ball.git
# Or download the repository ZIP from GitHub and run:
python -m crystal_cli --help
```

## Quick start

```bash
# 1. Verify runtime and SQLite WAL readiness
crystal --no-color doctor

# 2. Run the built-in sprint demo (sealed receipt, storm windows, rolling backtest)
crystal demo

# 3. Export the dark-mode interactive Fan-Chart & Calibration Dossier
crystal demo --format html --output dossier.html

# 4. Run rolling-origin calibration autopsy
crystal calibrate --demo --format markdown
```

## Detailed workflow

![Crystal Ball component architecture](assets/architecture.png)

1. **Input and temporal hygiene (`import`, `inspect`)**: Every event carries `recorded_at` and `effective_at`. When building features at `forecast_origin`, any event recorded after `forecast_origin` is blocked and counted under `leaks_prevented`. Stage queue depth, status age, dependency readiness, and explicit missingness flags are computed from the clean snapshot.
2. **Survival and DAG core (`forecast`)**: Completed tasks and right-censored active tasks feed stage-level Kaplan-Meier survival curves $S(t)$. Conditioned on elapsed age $a$, deterministic seeded draws sample remaining durations $S(a + r) / S(a)$ adjusted for queue pressure and blocked dependencies, then propagate across the topologically sorted `depends_on` DAG.
3. **Storm windows and sealed receipts**: Simulated intervals are binned into 12-hour windows per stage to flag concurrency storms above stage capacity. Before outcomes arrive, Crystal Ball seals a SHA-256 `receipt_digest` in SQLite WAL storage and exports canonical JSON-LD.
4. **Calibration autopsy and fallback (`calibrate`, `backtest`, `alerts`, `verify`)**: Rolling-origin evaluation computes MAE, pinball loss (`p10`, `p50`, `p80`, `p90`), 80%/90% interval coverage, and Brier score. If sample count falls below threshold or coverage drifts, the engine switches to the empirical quantile baseline automatically and raises a calibration alert.

## Commands and options

Global flags (work before or after any subcommand):
- `--help`, `--version`
- `--config <path>`
- `--output <path>`, `-o <path>`
- `--format {text,json,jsonld,markdown,html}`, `-f`
- `--verbose`, `-v`, `--quiet`, `-q`
- `--dry-run`, `--no-color`, `--db <path>`

Subcommands:
- `doctor`: inspect Python runtime, SQLite WAL path, and policy status.
- `demo`: run the full sprint trace with right-censored stuck tasks and future leak guards.
- `inspect`: display the strict as-of feature snapshot at `--origin`.
- `import <events.json|csv>`: load timestamped task events from native JSON or GitHub Projects v2 / Linear CSV exports into SQLite WAL storage.
- `forecast`: compute fan bands, detect storm windows, and optionally `--seal` the receipt.
- `calibrate` / `backtest`: run rolling-origin evaluation and check fallback triggers.
- `alerts`: list storm windows, stuck tasks, deadline risks, and calibration warnings.
- `verify`: recompute and verify the SHA-256 receipt digest and zero-leakage count.
- `export`: output JSON-LD, HTML Dossier, Markdown, or JSON.
- `mcp`: start the stdio MCP 2026 JSON-RPC 2.0 server.
- `install-host {claude,antigravity,codex}`: print host MCP registration config.

## Testing

```bash
python -m unittest discover -s tests -v
```

## License

MIT License. Copyright (c) 2026 Himanshu Tripathi. See [LICENSE](LICENSE).
