"""Labelled SIMULATED demo seed.

Chain names are generic demo networks, amounts/transfers/validators are
invented, and nothing here is read from any live chain or bridge.
"""
from datetime import datetime, timedelta, timezone

from .validation import iso


def seed_demo(svc):
    if svc.list_chains():
        return {"seeded": False, "analytics": svc.analytics()}
    now = datetime.now(timezone.utc)
    for chain in [
        {"id": "demo-eth", "name": "Demo Ethereum-like L1", "chain_id": 900001,
         "native_token": "DETH", "finality_seconds": 780},
        {"id": "demo-l2", "name": "Demo Rollup L2", "chain_id": 900002,
         "native_token": "DETH", "finality_seconds": 60},
        {"id": "demo-alt", "name": "Demo Alt L1", "chain_id": 900003,
         "native_token": "DALT", "finality_seconds": 12},
    ]:
        svc.add_chain(chain)
    for route in [
        {"id": "eth-l2-usdc", "source_chain": "demo-eth",
         "destination_chain": "demo-l2", "token": "USDC",
         "bridge_type": "lock_mint", "fee_bps": 10, "min_amount": 1,
         "max_amount": 1000000, "expected_seconds": 900},
        {"id": "l2-eth-usdc", "source_chain": "demo-l2",
         "destination_chain": "demo-eth", "token": "USDC",
         "bridge_type": "burn_mint", "fee_bps": 10, "min_amount": 1,
         "max_amount": 1000000, "expected_seconds": 900},
        {"id": "eth-alt-weth", "source_chain": "demo-eth",
         "destination_chain": "demo-alt", "token": "WETH",
         "bridge_type": "liquidity_pool", "fee_bps": 25, "min_amount": 0.01,
         "max_amount": 500, "expected_seconds": 600},
    ]:
        svc.add_route(route)
    for v in [
        {"id": "val-1", "name": "Demo Validator One",
         "route_ids": ["eth-l2-usdc", "l2-eth-usdc"], "status": "active",
         "stake": 1000},
        {"id": "val-2", "name": "Demo Validator Two",
         "route_ids": ["eth-l2-usdc"], "status": "degraded",
         "missed_attestations": 7, "stake": 800},
        {"id": "val-3", "name": "Demo Relayer Three",
         "route_ids": ["eth-alt-weth"], "status": "offline", "stake": 500},
    ]:
        svc.upsert_validator(v)
    svc.upsert_reserve({"route_id": "eth-l2-usdc", "locked_amount": 1000000,
                        "circulating_wrapped": 1000000})
    # Deliberately under-collateralised demo reserve (ratio 0.97) so the
    # reserve anomaly + alert path is visible in the demo.
    svc.upsert_reserve({"route_id": "eth-alt-weth", "locked_amount": 97,
                        "circulating_wrapped": 100})

    def xfer(route, amount, minutes_ago, steps, sender="demo-sender"):
        created = now - timedelta(minutes=minutes_ago)
        t = svc.create_transfer({
            "route_id": route, "amount": amount, "sender": sender,
            "recipient": "demo-recipient", "created_at": iso(created),
            "source_tx": f"demo-tx-{route}-{minutes_ago}-{amount}"})
        at = created
        for status in steps:
            at = at + timedelta(minutes=4)
            t = svc.advance_transfer(t["id"], {"status": status, "at": iso(at)})
        return t

    done = ["source_confirmed", "relaying", "destination_released", "completed"]
    for i, amount in enumerate([120, 250, 80, 400, 95, 300]):
        xfer("eth-l2-usdc", amount, 300 - i * 20, done)
    xfer("eth-l2-usdc", 50000, 120, done)          # amount spike vs median
    xfer("eth-l2-usdc", 600, 20, ["source_confirmed", "relaying"])  # in flight
    xfer("l2-eth-usdc", 150, 400, ["source_confirmed"])              # stuck
    xfer("eth-alt-weth", 2.5, 60, done)
    xfer("eth-alt-weth", 1.0, 50, ["source_confirmed", "failed"])

    for rule in [
        {"id": "reserve-below-1", "metric": "reserve_ratio", "operator": "<",
         "threshold": 1.0, "severity": "critical",
         "description": "Wrapped supply exceeds locked reserves"},
        {"id": "any-stuck", "metric": "stuck_count", "operator": ">",
         "threshold": 0, "severity": "warning",
         "description": "At least one transfer is stuck"},
        {"id": "validator-offline", "metric": "offline_validators",
         "operator": ">", "threshold": 0, "severity": "warning",
         "description": "A validator/relayer is offline"},
    ]:
        svc.add_alert_rule(rule)
    evaluation = svc.evaluate_alerts()
    return {"seeded": True, "simulated": True,
            "incidents_created": len(evaluation["incidents_created"]),
            "anomalies": svc.detect_anomalies(),
            "analytics": svc.analytics()}
