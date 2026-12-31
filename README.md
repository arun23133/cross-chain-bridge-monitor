# Cross-Chain Bridge Monitor

A cross-chain bridge **monitoring and risk platform** in **pure Python
(stdlib only, zero dependencies)**: bridge routes across chains, a transfer
lifecycle state machine, validator/relayer health, reserve/liquidity
monitoring, anomaly detection, alert rules with incidents, analytics, a REST
API, a web demo UI and a CLI.

> **All demo data is simulated and labelled as such.** Demo chains are generic
> fictional networks and every transfer/validator/reserve figure is invented.
> This service does **not** connect to any live chain, relayer or bridge
> contract — it implements the monitoring/risk layer that would sit on top of
> such feeds, with caller-supplied data.

## The problem

Bridges are the highest-value targets in Web3: locked reserves on one chain
back wrapped supply on another, and a stuck relayer, a drained reserve or a
compromised validator set can turn into unbacked wrapped tokens within hours.
Operators need one place that answers, continuously:

1. **Are transfers completing?** Which ones are stuck, for how long, on which route?
2. **Are reserves backing the wrapped supply?** Reserve ratio per route, with
   warning/critical bands.
3. **Are validators/relayers healthy?** Offline, jailed or degraded operators
   surfaced before they stall a route.
4. **Did anything anomalous move?** Amount spikes versus the route's own
   median, pending transfers on a disabled route.
5. **Who is handling it?** Alert rules open de-duplicated incidents with an
   acknowledge/resolve workflow instead of paging repeatedly for one issue.

## Features

| Area | What is implemented |
|---|---|
| Registry | Chains (id, chain-id, native token, finality) and routes (source → destination, token, bridge type `lock_mint`/`burn_mint`/`liquidity_pool`/`native`, fee bps, min/max amount, expected duration, enable/disable) |
| Transfers | Lifecycle `initiated → source_confirmed → relaying → destination_released → completed` (+ `failed` from any non-terminal state), fee/net amount, duplicate `source_tx` rejection, full status history, illegal-transition conflicts |
| Validators | Relayer/validator registry per route: `active`/`degraded`/`offline`/`jailed`, heartbeat, missed attestations, stake |
| Reserves | Locked vs circulating-wrapped per route, reserve ratio, health bands (healthy ≥ 1.0, warning < 1.0, critical < 0.98, unknown when nothing is wrapped) |
| Anomaly detection | Stuck transfers (age > 3× route expected duration), amount spikes (≥ 10× route median), reserve-ratio breaches, offline/jailed/degraded validators, pending transfers on disabled routes — each with severity + human-readable detail |
| Alerts | Rules over metrics (`reserve_ratio`, `stuck_count`, `offline_validators`, `failed_count`, `pending_count`, `amount_spike_count`) with operators; evaluation opens one incident per firing rule (no duplicates while open/acknowledged; reopens after resolve) |
| Incidents | Open → acknowledged → resolved workflow with notes; resolved incidents cannot be reopened |
| Analytics | Transfers by status/route, volume by token, pending/stuck counts, completion rate, average completion time, validator mix, reserve health, incident counts |
| API | REST JSON API on stdlib `http.server` (threaded), typed errors (422/404/409), body-size cap, security headers (CSP, nosniff, frame denial) |
| Web demo UI | Dashboard: stats, create/advance transfers, anomalies, reserves, validators, incidents with resolve actions; all values HTML-escaped |
| CLI | `demo`, `serve`, `analytics`, `routes`, `transfers`, `create-transfer`, `advance`, `anomalies`, `check` |
| Persistence | Thread-safe JSON store with atomic replace; in-memory mode for tests |
| Validation | Strict types everywhere: NaN/infinity/booleans rejected as numbers, id patterns, amount bounds per route, ISO-8601 timestamps, backwards transitions rejected |

## Architecture

```
bridge_monitor/
  validation.py  strict input helpers (numbers, ids, timestamps)
  service.py     BridgeService — registry, lifecycle, reserves, anomalies,
                 alert evaluation, incidents, analytics
  store.py       thread-safe atomic JSON persistence
  server.py      REST API + static web UI (stdlib http.server)
  cli.py         argparse CLI
  demo_data.py   labelled simulated seed (incl. a stuck transfer, an
                 under-collateralised reserve and an offline relayer)
  web/index.html vanilla-JS demo dashboard (no build step)
tests/           45 unittest tests (lifecycle, anomalies, alerts, API, security)
examples/        runnable demo + sample transfer JSON
```

Errors are typed (`ValidationError` 422, `NotFoundError` 404,
`ConflictError` 409). Anomaly detection is a pure read; alert evaluation is
the only path that creates incidents, and it de-duplicates per rule.

## Quickstart

Requires Python 3.10+. No dependencies to install.

```bash
git clone https://github.com/arun23133/cross-chain-bridge-monitor.git && cd cross-chain-bridge-monitor

# 1) Seed labelled simulated demo data and print anomalies + analytics
python -m bridge_monitor --data /tmp/bridge-demo.json demo

# 2) Run the API + web demo UI
python -m bridge_monitor --data /tmp/bridge-demo.json serve --seed-demo --port 8773
# open http://127.0.0.1:8773

# 3) Create a transfer from the CLI
python -m bridge_monitor --data /tmp/bridge-demo.json create-transfer '{"route_id":"eth-l2-usdc","amount":250,"sender":"demo-sender","recipient":"demo-recipient"}'

# 4) Run the tests
python -m unittest discover -s tests -v
```

Real output from step 1 (analytics line trimmed):

```
SIMULATED demo data (no live chains).
Seeded: True  Incidents created: 3
Anomalies:
  [critical] reserve_ratio: reserve ratio 0.97 on route eth-alt-weth (locked 97.0 vs wrapped 100.0)
  [critical] stuck_transfer: transfer xfer-0009 in source_confirmed for 24000s, budget 2700s (3.0x expected 900s)
  [critical] validator_offline: validator Demo Relayer Three (val-3) is offline
  [warning] amount_spike: amount 50000.0 is 181.8x the route median 275.0
  [warning] validator_degraded: validator Demo Validator Two (val-2) is degraded, 7 missed attestations
Analytics: {"simulated_data": true, "chains": 3, "routes": 3, "transfers": 11, ...
  "pending": 2, "completion_rate": 0.8889, "stuck_transfers": 1, "anomalies": 5, ...}
```

## API reference

| Method | Path | Description |
|---|---|---|
| GET | `/health`, `/api/analytics` | Analytics summary |
| GET/POST | `/api/chains`, `/api/routes` | Chain/route registry |
| POST | `/api/routes/{id}/enabled` | Enable/disable a route |
| GET/POST | `/api/transfers` (`?status=&route_id=&limit=`) | List / create transfers |
| GET | `/api/transfers/{id}` | One transfer with history |
| POST | `/api/transfers/{id}/advance` | Lifecycle transition |
| GET/POST | `/api/validators` (`?status=`) | Validator/relayer health |
| GET/POST | `/api/reserves` | Reserve ratio per route |
| GET | `/api/anomalies` | Current anomalies (pure read) |
| GET/POST | `/api/alert-rules` | Alert rules |
| POST | `/api/alerts/evaluate` | Evaluate rules, open incidents |
| GET | `/api/incidents` (`?status=`) | Incidents |
| POST | `/api/incidents/{id}/update` | Acknowledge/resolve, add note |

```bash
curl -s -X POST localhost:8773/api/transfers -H 'Content-Type: application/json' \
  -d '{"route_id":"eth-l2-usdc","amount":250,"sender":"demo-sender","recipient":"demo-recipient"}'
curl -s localhost:8773/api/anomalies
```

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `BRIDGE_HOST` / `BRIDGE_PORT` | `127.0.0.1` / `8773` | API bind address |
| `BRIDGE_DATA` | `data/bridge.json` | JSON persistence file |
| `BRIDGE_STUCK_MULTIPLIER` | `3.0` | Stuck budget = multiplier × route expected seconds |

Docker (local demo only — see Limitations):
`docker build -t bridge-monitor . && docker run -p 127.0.0.1:8773:8773 bridge-monitor`

## Limitations (honest)

- **No live chain integration.** Nothing here reads blocks, events, proofs or
  relayer APIs; all state is caller-supplied (or the labelled simulated
  seed). Wiring real indexers/relayer feeds is future work, and no
  production bridge-safety claim is made.
- **No authentication, TLS or rate limiting.** The API can create transfers,
  disable routes and resolve incidents; bind it to localhost (the default)
  and never publish it on an untrusted network. The Docker image binds
  `0.0.0.0` inside the container, so publish it as
  `-p 127.0.0.1:8773:8773` as above.
- Anomaly thresholds (3× expected duration, 10× median spike, 1.0/0.98
  reserve bands) are configurable starting points, not tuned production
  values; the spike detector needs ≥ 5 transfers on a route.
- Amounts are floats in token units (demo-grade); a production system should
  use integer base units / `Decimal` per token decimals.
- Timestamps without a timezone offset are interpreted as UTC.
- JSON-file persistence suits demo/single-instance use, not multi-writer
  production traffic. Alert evaluation is pull-based (call
  `/api/alerts/evaluate` or CLI `check`); there is no scheduler/pager hook.

## Roadmap

- [ ] Chain event indexers (lock/mint/burn/release) feeding transfers + reserves automatically
- [ ] Finality/reorg awareness per chain and proof-verification status per transfer
- [ ] Scheduled alert evaluation with webhook/pager delivery and escalation
- [ ] Per-route latency percentiles and validator uptime history
- [ ] Integer base-unit amounts with per-token decimals
- [ ] Authenticated multi-operator incident assignment

## Author

Built by **Arun Patil** — Web3/blockchain & fintech. MIT licensed; see
`LICENSE` and `CONTRIBUTING.md`.
