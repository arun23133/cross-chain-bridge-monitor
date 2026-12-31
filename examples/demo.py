"""Runnable demo: seed labelled simulated data, print anomalies + analytics.

Run from the repo root:  python examples/demo.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge_monitor.demo_data import seed_demo
from bridge_monitor.service import BridgeService
from bridge_monitor.store import JsonStore


def main():
    svc = BridgeService(JsonStore())  # in-memory
    result = seed_demo(svc)
    print("SIMULATED demo data (no live chains).")
    print(f"Incidents created: {result['incidents_created']}")
    for a in result["anomalies"]:
        print(f"  [{a['severity']}] {a['type']}: {a['detail']}")
    print("Analytics:", json.dumps(result["analytics"]))


if __name__ == "__main__":
    main()
