# Contributing

Stdlib-only Python project — please keep runtime dependencies at zero.

1. Fork, branch, add your feature **with tests** (domain logic lives in `bridge_monitor/service.py`).
2. Run `python -m unittest discover -s tests -v` — all tests must pass.
3. Every anomaly/alert must carry a human-readable `detail` string; unexplained alerts will not be merged.
4. Never commit real chain/bridge/customer data and never claim live-chain connectivity that does not exist; demo data must be labelled simulated.
