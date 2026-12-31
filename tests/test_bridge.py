import math
import tempfile
import unittest
from pathlib import Path

from bridge_monitor.demo_data import seed_demo
from bridge_monitor.errors import ConflictError, NotFoundError, ValidationError
from bridge_monitor.service import BridgeService
from bridge_monitor.store import JsonStore

T0 = "2026-01-01T00:00:00Z"


def make_svc(path=None):
    svc = BridgeService(JsonStore(path))
    svc.add_chain({"id": "a", "name": "Chain A", "chain_id": 1,
                   "native_token": "A"})
    svc.add_chain({"id": "b", "name": "Chain B", "chain_id": 2,
                   "native_token": "B"})
    svc.add_route({"id": "a-b-usdc", "source_chain": "a",
                   "destination_chain": "b", "token": "usdc", "fee_bps": 10,
                   "min_amount": 1, "max_amount": 100000,
                   "expected_seconds": 600})
    return svc


def xfer(svc, amount=100, at=T0, **kw):
    return svc.create_transfer({"route_id": "a-b-usdc", "amount": amount,
                                "sender": "s", "recipient": "r",
                                "created_at": at, **kw})


class ChainsRoutesTest(unittest.TestCase):
    def setUp(self):
        self.svc = make_svc()

    def test_chain_and_route_created_token_uppercased(self):
        self.assertEqual(len(self.svc.list_chains()), 2)
        self.assertEqual(self.svc.list_routes()[0]["token"], "USDC")

    def test_duplicate_chain_conflict(self):
        with self.assertRaises(ConflictError):
            self.svc.add_chain({"id": "a", "name": "x", "chain_id": 9,
                                "native_token": "X"})

    def test_route_unknown_chain_404(self):
        with self.assertRaises(NotFoundError):
            self.svc.add_route({"id": "r2", "source_chain": "a",
                                "destination_chain": "nope", "token": "T",
                                "max_amount": 10})

    def test_route_same_chain_rejected(self):
        with self.assertRaises(ValidationError):
            self.svc.add_route({"id": "r2", "source_chain": "a",
                                "destination_chain": "a", "token": "T",
                                "max_amount": 10})

    def test_route_min_above_max_rejected(self):
        with self.assertRaises(ValidationError):
            self.svc.add_route({"id": "r2", "source_chain": "a",
                                "destination_chain": "b", "token": "T",
                                "min_amount": 10, "max_amount": 5})

    def test_bad_id_and_bool_chain_id_rejected(self):
        with self.assertRaises(ValidationError):
            self.svc.add_chain({"id": "<script>", "name": "x", "chain_id": 1,
                                "native_token": "X"})
        with self.assertRaises(ValidationError):
            self.svc.add_chain({"id": "c", "name": "x", "chain_id": True,
                                "native_token": "X"})

    def test_disable_route_blocks_new_transfers(self):
        self.svc.set_route_enabled("a-b-usdc", False)
        with self.assertRaises(ConflictError):
            xfer(self.svc)


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.svc = make_svc()

    def test_create_computes_fee_and_net(self):
        t = xfer(self.svc, 1000)
        self.assertEqual((t["fee"], t["net_amount"]), (1.0, 999.0))
        self.assertEqual(t["status"], "initiated")

    def test_full_lifecycle_and_history(self):
        t = xfer(self.svc)
        for i, s in enumerate(["source_confirmed", "relaying",
                               "destination_released", "completed"]):
            t = self.svc.advance_transfer(
                t["id"], {"status": s, "at": f"2026-01-01T00:0{i + 1}:00Z"})
        self.assertEqual(t["status"], "completed")
        self.assertIsNotNone(t["completed_at"])
        self.assertEqual(len(t["history"]), 5)

    def test_illegal_transition_conflict(self):
        t = xfer(self.svc)
        with self.assertRaises(ConflictError):
            self.svc.advance_transfer(t["id"], {"status": "completed"})

    def test_terminal_state_is_final(self):
        t = xfer(self.svc)
        self.svc.advance_transfer(t["id"], {"status": "failed",
                                            "at": "2026-01-01T00:01:00Z"})
        with self.assertRaises(ConflictError):
            self.svc.advance_transfer(t["id"], {"status": "relaying"})

    def test_amount_bounds_enforced(self):
        with self.assertRaises(ValidationError):
            xfer(self.svc, 0.5)
        with self.assertRaises(ValidationError):
            xfer(self.svc, 100001)

    def test_nan_inf_bool_amounts_rejected(self):
        for bad in (math.nan, math.inf, -math.inf, True, "100"):
            with self.assertRaises(ValidationError):
                xfer(self.svc, bad)

    def test_duplicate_source_tx_conflict(self):
        xfer(self.svc, source_tx="0xabc")
        with self.assertRaises(ConflictError):
            xfer(self.svc, source_tx="0xabc")

    def test_unknown_route_and_transfer_404(self):
        with self.assertRaises(NotFoundError):
            self.svc.create_transfer({"route_id": "nope", "amount": 5,
                                      "sender": "s", "recipient": "r"})
        with self.assertRaises(NotFoundError):
            self.svc.get_transfer("xfer-9999")

    def test_backwards_transition_time_rejected(self):
        t = xfer(self.svc, at="2026-01-01T01:00:00Z")
        with self.assertRaises(ValidationError):
            self.svc.advance_transfer(
                t["id"], {"status": "source_confirmed", "at": T0})

    def test_list_filter_by_status(self):
        xfer(self.svc)
        t2 = xfer(self.svc)
        self.svc.advance_transfer(t2["id"], {"status": "failed",
                                             "at": "2026-01-01T00:01:00Z"})
        self.assertEqual(len(self.svc.list_transfers(status="failed")), 1)
        with self.assertRaises(ValidationError):
            self.svc.list_transfers(status="bogus")


class ReservesValidatorsTest(unittest.TestCase):
    def setUp(self):
        self.svc = make_svc()

    def test_reserve_healthy_warning_critical(self):
        r = self.svc.upsert_reserve({"route_id": "a-b-usdc",
                                     "locked_amount": 100,
                                     "circulating_wrapped": 100})
        self.assertEqual((r["reserve_ratio"], r["health"]), (1.0, "healthy"))
        r = self.svc.upsert_reserve({"route_id": "a-b-usdc",
                                     "locked_amount": 99,
                                     "circulating_wrapped": 100})
        self.assertEqual(r["health"], "warning")
        r = self.svc.upsert_reserve({"route_id": "a-b-usdc",
                                     "locked_amount": 90,
                                     "circulating_wrapped": 100})
        self.assertEqual(r["health"], "critical")

    def test_reserve_zero_wrapped_ratio_undefined(self):
        r = self.svc.upsert_reserve({"route_id": "a-b-usdc",
                                     "locked_amount": 5,
                                     "circulating_wrapped": 0})
        self.assertIsNone(r["reserve_ratio"])
        self.assertEqual(r["health"], "unknown")

    def test_reserve_unknown_route_and_negative_rejected(self):
        with self.assertRaises(NotFoundError):
            self.svc.upsert_reserve({"route_id": "nope", "locked_amount": 1,
                                     "circulating_wrapped": 1})
        with self.assertRaises(ValidationError):
            self.svc.upsert_reserve({"route_id": "a-b-usdc",
                                     "locked_amount": -1,
                                     "circulating_wrapped": 1})

    def test_validator_upsert_and_filter(self):
        self.svc.upsert_validator({"id": "v1", "name": "V1",
                                   "route_ids": ["a-b-usdc"],
                                   "status": "offline"})
        self.svc.upsert_validator({"id": "v1", "name": "V1",
                                   "route_ids": ["a-b-usdc"],
                                   "status": "active"})
        self.assertEqual(len(self.svc.list_validators()), 1)
        self.assertEqual(len(self.svc.list_validators("offline")), 0)

    def test_validator_unknown_route_404(self):
        with self.assertRaises(NotFoundError):
            self.svc.upsert_validator({"id": "v1", "name": "V1",
                                       "route_ids": ["nope"]})


class AnomalyAlertTest(unittest.TestCase):
    def setUp(self):
        self.svc = make_svc()

    def test_stuck_transfer_detected_after_budget(self):
        xfer(self.svc, at=T0)  # budget = 600s * 3 = 1800s
        self.assertEqual(self.svc.detect_anomalies("2026-01-01T00:20:00Z"), [])
        found = self.svc.detect_anomalies("2026-01-01T01:00:00Z")
        self.assertEqual([a["type"] for a in found], ["stuck_transfer"])
        self.assertEqual(found[0]["severity"], "critical")

    def test_completed_transfer_never_stuck(self):
        t = xfer(self.svc, at=T0)
        for i, s in enumerate(["source_confirmed", "relaying",
                               "destination_released", "completed"]):
            self.svc.advance_transfer(
                t["id"], {"status": s, "at": f"2026-01-01T00:0{i + 1}:00Z"})
        self.assertEqual(self.svc.detect_anomalies("2027-01-01T00:00:00Z"), [])

    def test_amount_spike_vs_median(self):
        for amount in (10, 12, 11, 13, 12):
            xfer(self.svc, amount, at="2026-01-01T00:00:00Z")
        xfer(self.svc, 5000, at="2026-01-01T00:00:00Z")
        types = [a["type"] for a in
                 self.svc.detect_anomalies("2026-01-01T00:05:00Z")]
        self.assertIn("amount_spike", types)

    def test_reserve_and_validator_anomalies(self):
        self.svc.upsert_reserve({"route_id": "a-b-usdc", "locked_amount": 50,
                                 "circulating_wrapped": 100})
        self.svc.upsert_validator({"id": "v1", "name": "V1", "status": "jailed"})
        self.svc.upsert_validator({"id": "v2", "name": "V2",
                                   "status": "degraded",
                                   "missed_attestations": 3})
        types = {a["type"] for a in self.svc.detect_anomalies()}
        self.assertEqual(types, {"reserve_ratio", "validator_offline",
                                 "validator_degraded"})

    def test_pending_on_disabled_route_anomaly(self):
        xfer(self.svc)
        self.svc.set_route_enabled("a-b-usdc", False)
        types = [a["type"] for a in
                 self.svc.detect_anomalies("2026-01-01T00:05:00Z")]
        self.assertIn("pending_on_disabled_route", types)

    def test_alert_opens_incident_once_then_reopens_after_resolve(self):
        self.svc.upsert_reserve({"route_id": "a-b-usdc", "locked_amount": 90,
                                 "circulating_wrapped": 100})
        self.svc.add_alert_rule({"id": "r1", "metric": "reserve_ratio",
                                 "operator": "<", "threshold": 1.0,
                                 "severity": "critical"})
        first = self.svc.evaluate_alerts()
        self.assertEqual(len(first["incidents_created"]), 1)
        self.assertEqual(first["metrics"]["reserve_ratio"], 0.9)
        self.assertEqual(len(self.svc.evaluate_alerts()["incidents_created"]), 0)
        inc = first["incidents_created"][0]
        self.svc.update_incident(inc["id"], {"status": "resolved",
                                             "note": "topped up"})
        self.assertEqual(len(self.svc.evaluate_alerts()["incidents_created"]), 1)

    def test_alert_not_firing_and_disabled_rule(self):
        self.svc.add_alert_rule({"id": "r1", "metric": "stuck_count",
                                 "operator": ">", "threshold": 5})
        self.svc.add_alert_rule({"id": "r2", "metric": "pending_count",
                                 "operator": ">=", "threshold": 0,
                                 "enabled": False})
        self.assertEqual(self.svc.evaluate_alerts()["incidents_created"], [])

    def test_incident_workflow_and_no_reopen(self):
        self.svc.add_alert_rule({"id": "r1", "metric": "pending_count",
                                 "operator": ">=", "threshold": 0})
        inc = self.svc.evaluate_alerts()["incidents_created"][0]
        inc = self.svc.update_incident(inc["id"],
                                       {"status": "acknowledged"})
        self.assertEqual(inc["status"], "acknowledged")
        inc = self.svc.update_incident(inc["id"], {"status": "resolved",
                                                    "note": "done"})
        self.assertEqual(inc["notes"][0]["note"], "done")
        with self.assertRaises(ConflictError):
            self.svc.update_incident(inc["id"], {"status": "open"})
        with self.assertRaises(ValidationError):
            self.svc.update_incident(inc["id"], {})

    def test_bad_alert_rule_rejected(self):
        with self.assertRaises(ValidationError):
            self.svc.add_alert_rule({"id": "r1", "metric": "nope",
                                     "operator": "<", "threshold": 1})
        with self.assertRaises(ValidationError):
            self.svc.add_alert_rule({"id": "r1", "metric": "stuck_count",
                                     "operator": "!=", "threshold": 1})
        with self.assertRaises(ValidationError):
            self.svc.add_alert_rule({"id": "r1", "metric": "stuck_count",
                                     "operator": "<", "threshold": math.inf})


class AnalyticsPersistenceDemoTest(unittest.TestCase):
    def test_analytics_counts_and_rates(self):
        svc = make_svc()
        t = xfer(svc, 100, at=T0)
        for i, s in enumerate(["source_confirmed", "relaying",
                               "destination_released", "completed"]):
            svc.advance_transfer(t["id"], {"status": s,
                                           "at": f"2026-01-01T00:1{i}:00Z"})
        t2 = xfer(svc, 50, at=T0)
        svc.advance_transfer(t2["id"], {"status": "failed",
                                        "at": "2026-01-01T00:02:00Z"})
        a = svc.analytics("2026-01-01T00:30:00Z")
        self.assertEqual(a["transfers"], 2)
        self.assertEqual(a["completion_rate"], 0.5)
        self.assertEqual(a["volume_by_token"], {"USDC": 150.0})
        self.assertTrue(a["simulated_data"])

    def test_persistence_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "bridge.json")
            svc = make_svc(path)
            xfer(svc)
            reloaded = BridgeService(JsonStore(path))
            self.assertEqual(len(reloaded.list_transfers()), 1)
            self.assertEqual(len(reloaded.list_routes()), 1)

    def test_corrupt_store_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json")
            with self.assertRaises(ValueError):
                JsonStore(str(path))

    def test_demo_seed_is_simulated_and_idempotent(self):
        svc = BridgeService(JsonStore())
        result = seed_demo(svc)
        self.assertTrue(result["seeded"])
        self.assertTrue(result["simulated"])
        self.assertGreaterEqual(result["incidents_created"], 1)
        types = {a["type"] for a in result["anomalies"]}
        self.assertTrue({"stuck_transfer", "reserve_ratio",
                         "validator_offline"} <= types)
        self.assertFalse(seed_demo(svc)["seeded"])
        self.assertTrue(all(c["simulated"] for c in svc.list_chains()))


if __name__ == "__main__":
    unittest.main()
