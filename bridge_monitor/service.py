"""Cross-chain bridge monitoring service.

All chain/transfer data handled here is *supplied by the caller* (or the
labelled simulated demo seed). This service never talks to a live chain,
relayer or bridge contract; it models the monitoring/risk layer that would
sit on top of such feeds.
"""
import copy
import statistics
from datetime import datetime, timezone

from .errors import ConflictError, NotFoundError, ValidationError
from .validation import (iso, opt_str, parse_time, req_bool, req_choice,
                         req_id, req_int, req_number, req_str)

BRIDGE_TYPES = {"lock_mint", "burn_mint", "liquidity_pool", "native"}
VALIDATOR_STATUSES = {"active", "degraded", "offline", "jailed"}
SEVERITIES = {"info", "warning", "critical"}
INCIDENT_STATUSES = {"open", "acknowledged", "resolved"}
# Transfer lifecycle. Terminal states have no outgoing transitions.
TRANSITIONS = {
    "initiated": {"source_confirmed", "failed"},
    "source_confirmed": {"relaying", "failed"},
    "relaying": {"destination_released", "failed"},
    "destination_released": {"completed", "failed"},
    "completed": set(),
    "failed": set(),
}
TERMINAL = {"completed", "failed"}
ALERT_METRICS = {"reserve_ratio", "stuck_count", "offline_validators",
                 "failed_count", "pending_count", "amount_spike_count"}
OPERATORS = {"<", "<=", ">", ">=", "=="}


def _compare(value, operator, threshold):
    return {"<": value < threshold, "<=": value <= threshold,
            ">": value > threshold, ">=": value >= threshold,
            "==": value == threshold}[operator]


class BridgeService:
    def __init__(self, store, stuck_multiplier=3.0,
                 reserve_warning_ratio=1.0, reserve_critical_ratio=0.98):
        self.store = store
        self.stuck_multiplier = float(stuck_multiplier)
        self.reserve_warning_ratio = float(reserve_warning_ratio)
        self.reserve_critical_ratio = float(reserve_critical_ratio)

    # -- internal ---------------------------------------------------------
    @property
    def _d(self):
        return self.store.data

    def _next_id(self, kind, prefix):
        n = int(self._d["counters"].get(kind, 0)) + 1
        self._d["counters"][kind] = n
        return f"{prefix}-{n:04d}"

    @staticmethod
    def _payload(payload):
        if not isinstance(payload, dict):
            raise ValidationError("request body must be a JSON object")
        return payload

    # -- chains & routes --------------------------------------------------
    def add_chain(self, payload):
        p = self._payload(payload)
        chain = {
            "id": req_id(p.get("id"), "id"),
            "name": req_str(p.get("name"), "name", 80),
            "chain_id": req_int(p.get("chain_id"), "chain_id", 0, 2**63 - 1),
            "native_token": req_str(p.get("native_token"), "native_token", 16),
            "finality_seconds": req_int(p.get("finality_seconds", 60),
                                        "finality_seconds", 0, 86400),
            "simulated": req_bool(p.get("simulated"), "simulated", True),
        }
        with self.store.lock:
            if chain["id"] in self._d["chains"]:
                raise ConflictError(f"chain {chain['id']} already exists")
            self._d["chains"][chain["id"]] = chain
            self.store.save()
        return copy.deepcopy(chain)

    def list_chains(self):
        with self.store.lock:
            return [copy.deepcopy(c) for c in
                    sorted(self._d["chains"].values(), key=lambda c: c["id"])]

    def add_route(self, payload):
        p = self._payload(payload)
        route = {
            "id": req_id(p.get("id"), "id"),
            "source_chain": req_id(p.get("source_chain"), "source_chain"),
            "destination_chain": req_id(p.get("destination_chain"),
                                        "destination_chain"),
            "token": req_str(p.get("token"), "token", 16).upper(),
            "bridge_type": req_choice(p.get("bridge_type", "lock_mint"),
                                      "bridge_type", BRIDGE_TYPES),
            "fee_bps": req_int(p.get("fee_bps", 10), "fee_bps", 0, 10000),
            "min_amount": req_number(p.get("min_amount", 0), "min_amount", 0),
            "max_amount": req_number(p.get("max_amount"), "max_amount", 0,
                                     exclusive_min=True),
            "expected_seconds": req_int(p.get("expected_seconds", 600),
                                        "expected_seconds", 1, 7 * 86400),
            "enabled": req_bool(p.get("enabled"), "enabled", True),
        }
        if route["source_chain"] == route["destination_chain"]:
            raise ValidationError("source and destination chains must differ")
        if route["min_amount"] > route["max_amount"]:
            raise ValidationError("min_amount must be <= max_amount")
        with self.store.lock:
            for cid in (route["source_chain"], route["destination_chain"]):
                if cid not in self._d["chains"]:
                    raise NotFoundError(f"chain {cid} not found")
            if route["id"] in self._d["routes"]:
                raise ConflictError(f"route {route['id']} already exists")
            self._d["routes"][route["id"]] = route
            self.store.save()
        return copy.deepcopy(route)

    def list_routes(self):
        with self.store.lock:
            return [copy.deepcopy(r) for r in
                    sorted(self._d["routes"].values(), key=lambda r: r["id"])]

    def set_route_enabled(self, route_id, enabled):
        enabled = req_bool(enabled, "enabled")
        with self.store.lock:
            route = self._d["routes"].get(route_id)
            if not route:
                raise NotFoundError(f"route {route_id} not found")
            route["enabled"] = enabled
            self.store.save()
            return copy.deepcopy(route)

    # -- validators / relayers --------------------------------------------
    def upsert_validator(self, payload):
        p = self._payload(payload)
        route_ids = p.get("route_ids", [])
        if not isinstance(route_ids, list) or len(route_ids) > 100:
            raise ValidationError("route_ids must be a list of at most 100 ids")
        route_ids = [req_id(r, "route_ids[]") for r in route_ids]
        validator = {
            "id": req_id(p.get("id"), "id"),
            "name": req_str(p.get("name"), "name", 80),
            "route_ids": route_ids,
            "status": req_choice(p.get("status", "active"), "status",
                                 VALIDATOR_STATUSES),
            "last_heartbeat": iso(parse_time(p.get("last_heartbeat"),
                                             "last_heartbeat")),
            "missed_attestations": req_int(p.get("missed_attestations", 0),
                                           "missed_attestations", 0, 10**9),
            "stake": req_number(p.get("stake", 0), "stake", 0),
        }
        with self.store.lock:
            for rid in route_ids:
                if rid not in self._d["routes"]:
                    raise NotFoundError(f"route {rid} not found")
            self._d["validators"][validator["id"]] = validator
            self.store.save()
        return copy.deepcopy(validator)

    def list_validators(self, status=None):
        if status is not None:
            req_choice(status, "status", VALIDATOR_STATUSES)
        with self.store.lock:
            vals = sorted(self._d["validators"].values(), key=lambda v: v["id"])
            return [copy.deepcopy(v) for v in vals
                    if status is None or v["status"] == status]

    # -- reserves -----------------------------------------------------------
    def upsert_reserve(self, payload):
        p = self._payload(payload)
        route_id = req_id(p.get("route_id"), "route_id")
        locked = req_number(p.get("locked_amount"), "locked_amount", 0)
        circulating = req_number(p.get("circulating_wrapped"),
                                 "circulating_wrapped", 0)
        with self.store.lock:
            route = self._d["routes"].get(route_id)
            if not route:
                raise NotFoundError(f"route {route_id} not found")
            reserve = {
                "route_id": route_id,
                "token": route["token"],
                "locked_amount": locked,
                "circulating_wrapped": circulating,
                "reserve_ratio": self._ratio(locked, circulating),
                "health": self._reserve_health(locked, circulating),
                "updated_at": iso(parse_time(p.get("updated_at"), "updated_at")),
            }
            self._d["reserves"][route_id] = reserve
            self.store.save()
        return copy.deepcopy(reserve)

    @staticmethod
    def _ratio(locked, circulating):
        if circulating == 0:
            return None  # nothing wrapped outstanding; ratio is undefined
        return round(locked / circulating, 6)

    def _reserve_health(self, locked, circulating):
        ratio = self._ratio(locked, circulating)
        if ratio is None:
            return "unknown"
        if ratio < self.reserve_critical_ratio:
            return "critical"
        if ratio < self.reserve_warning_ratio:
            return "warning"
        return "healthy"

    def list_reserves(self):
        with self.store.lock:
            out = []
            for r in sorted(self._d["reserves"].values(),
                            key=lambda x: x["route_id"]):
                item = copy.deepcopy(r)
                item["health"] = self._reserve_health(
                    r["locked_amount"], r["circulating_wrapped"])
                out.append(item)
            return out

    # -- transfers ----------------------------------------------------------
    def create_transfer(self, payload):
        p = self._payload(payload)
        route_id = req_id(p.get("route_id"), "route_id")
        amount = req_number(p.get("amount"), "amount", 0, exclusive_min=True)
        created = parse_time(p.get("created_at"), "created_at")
        with self.store.lock:
            route = self._d["routes"].get(route_id)
            if not route:
                raise NotFoundError(f"route {route_id} not found")
            if not route["enabled"]:
                raise ConflictError(f"route {route_id} is disabled")
            if amount < route["min_amount"] or amount > route["max_amount"]:
                raise ValidationError(
                    f"amount must be between {route['min_amount']} and "
                    f"{route['max_amount']} for route {route_id}")
            source_tx = opt_str(p.get("source_tx"), "source_tx", "", 128)
            if source_tx and any(t["source_tx"] == source_tx
                                 for t in self._d["transfers"].values()):
                raise ConflictError(f"source_tx {source_tx} already tracked")
            fee = round(amount * route["fee_bps"] / 10000.0, 8)
            transfer = {
                "id": self._next_id("transfer", "xfer"),
                "route_id": route_id,
                "source_chain": route["source_chain"],
                "destination_chain": route["destination_chain"],
                "token": route["token"],
                "amount": amount,
                "fee": fee,
                "net_amount": round(amount - fee, 8),
                "sender": req_str(p.get("sender"), "sender", 128),
                "recipient": req_str(p.get("recipient"), "recipient", 128),
                "source_tx": source_tx,
                "destination_tx": "",
                "status": "initiated",
                "created_at": iso(created),
                "updated_at": iso(created),
                "completed_at": None,
                "history": [{"status": "initiated", "at": iso(created),
                             "note": "transfer created"}],
            }
            self._d["transfers"][transfer["id"]] = transfer
            self.store.save()
        return copy.deepcopy(transfer)

    def advance_transfer(self, transfer_id, payload):
        p = self._payload(payload)
        new_status = req_choice(p.get("status"), "status", set(TRANSITIONS))
        at = parse_time(p.get("at"), "at")
        note = opt_str(p.get("note"), "note", "", 300)
        dest_tx = opt_str(p.get("destination_tx"), "destination_tx", "", 128)
        with self.store.lock:
            t = self._d["transfers"].get(transfer_id)
            if not t:
                raise NotFoundError(f"transfer {transfer_id} not found")
            if new_status not in TRANSITIONS[t["status"]]:
                raise ConflictError(
                    f"cannot move transfer from {t['status']} to {new_status}; "
                    f"allowed: {sorted(TRANSITIONS[t['status']]) or 'none (terminal)'}")
            if at < parse_time(t["updated_at"]):
                raise ValidationError("transition time must not go backwards")
            t["status"] = new_status
            t["updated_at"] = iso(at)
            if dest_tx:
                t["destination_tx"] = dest_tx
            if new_status == "completed":
                t["completed_at"] = iso(at)
            t["history"].append({"status": new_status, "at": iso(at),
                                 "note": note})
            self.store.save()
            return copy.deepcopy(t)

    def get_transfer(self, transfer_id):
        with self.store.lock:
            t = self._d["transfers"].get(transfer_id)
            if not t:
                raise NotFoundError(f"transfer {transfer_id} not found")
            return copy.deepcopy(t)

    def list_transfers(self, status=None, route_id=None, limit=200):
        if status is not None:
            req_choice(status, "status", set(TRANSITIONS))
        limit = req_int(limit, "limit", 1, 1000)
        with self.store.lock:
            items = sorted(self._d["transfers"].values(),
                           key=lambda t: (t["created_at"], t["id"]),
                           reverse=True)
            items = [t for t in items
                     if (status is None or t["status"] == status)
                     and (route_id is None or t["route_id"] == route_id)]
            return copy.deepcopy(items[:limit])

    # -- anomaly detection --------------------------------------------------
    def detect_anomalies(self, now=None):
        """Pure read: returns anomaly dicts, creates nothing."""
        now = parse_time(now, "now") if now is not None \
            else datetime.now(timezone.utc)
        anomalies = []
        with self.store.lock:
            routes = copy.deepcopy(self._d["routes"])
            transfers = copy.deepcopy(list(self._d["transfers"].values()))
            validators = copy.deepcopy(list(self._d["validators"].values()))
            reserves = copy.deepcopy(list(self._d["reserves"].values()))

        for t in transfers:
            if t["status"] in TERMINAL:
                continue
            route = routes.get(t["route_id"])
            if route is None:
                continue
            age = (now - parse_time(t["created_at"])).total_seconds()
            budget = route["expected_seconds"] * self.stuck_multiplier
            if age > budget:
                anomalies.append({
                    "type": "stuck_transfer", "severity": "critical",
                    "transfer_id": t["id"], "route_id": t["route_id"],
                    "detail": f"transfer {t['id']} in {t['status']} for "
                              f"{int(age)}s, budget {int(budget)}s "
                              f"({self.stuck_multiplier}x expected "
                              f"{route['expected_seconds']}s)"})
            if not route["enabled"]:
                anomalies.append({
                    "type": "pending_on_disabled_route", "severity": "warning",
                    "transfer_id": t["id"], "route_id": t["route_id"],
                    "detail": f"transfer {t['id']} pending on disabled "
                              f"route {t['route_id']}"})

        by_route = {}
        for t in transfers:
            by_route.setdefault(t["route_id"], []).append(t)
        for route_id, items in by_route.items():
            if len(items) < 5:
                continue
            amounts = [t["amount"] for t in items]
            median = statistics.median(amounts)
            if median <= 0:
                continue
            for t in items:
                if t["amount"] >= 10 * median and t["amount"] > median:
                    anomalies.append({
                        "type": "amount_spike", "severity": "warning",
                        "transfer_id": t["id"], "route_id": route_id,
                        "detail": f"amount {t['amount']} is "
                                  f"{t['amount'] / median:.1f}x the route "
                                  f"median {median}"})

        for r in reserves:
            health = self._reserve_health(r["locked_amount"],
                                          r["circulating_wrapped"])
            if health in ("warning", "critical"):
                anomalies.append({
                    "type": "reserve_ratio", "severity": health,
                    "route_id": r["route_id"],
                    "detail": f"reserve ratio {r['reserve_ratio']} on route "
                              f"{r['route_id']} (locked {r['locked_amount']} "
                              f"vs wrapped {r['circulating_wrapped']})"})

        for v in validators:
            if v["status"] in ("offline", "jailed"):
                anomalies.append({
                    "type": "validator_offline", "severity": "critical",
                    "validator_id": v["id"],
                    "detail": f"validator {v['name']} ({v['id']}) is "
                              f"{v['status']}"})
            elif v["status"] == "degraded":
                anomalies.append({
                    "type": "validator_degraded", "severity": "warning",
                    "validator_id": v["id"],
                    "detail": f"validator {v['name']} ({v['id']}) is degraded, "
                              f"{v['missed_attestations']} missed attestations"})
        order = {"critical": 0, "warning": 1, "info": 2}
        anomalies.sort(key=lambda a: (order[a["severity"]], a["type"],
                                      a.get("transfer_id", "")))
        return anomalies

    # -- alert rules & incidents ---------------------------------------------
    def add_alert_rule(self, payload):
        p = self._payload(payload)
        rule = {
            "id": req_id(p.get("id"), "id"),
            "metric": req_choice(p.get("metric"), "metric", ALERT_METRICS),
            "operator": req_choice(p.get("operator"), "operator", OPERATORS),
            "threshold": req_number(p.get("threshold"), "threshold"),
            "severity": req_choice(p.get("severity", "warning"), "severity",
                                   SEVERITIES),
            "enabled": req_bool(p.get("enabled"), "enabled", True),
            "description": opt_str(p.get("description"), "description", "", 300),
        }
        with self.store.lock:
            if rule["id"] in self._d["alert_rules"]:
                raise ConflictError(f"alert rule {rule['id']} already exists")
            self._d["alert_rules"][rule["id"]] = rule
            self.store.save()
        return copy.deepcopy(rule)

    def list_alert_rules(self):
        with self.store.lock:
            return [copy.deepcopy(r) for r in sorted(
                self._d["alert_rules"].values(), key=lambda r: r["id"])]

    def _metric_values(self, now):
        anomalies = self.detect_anomalies(now)
        with self.store.lock:
            transfers = list(self._d["transfers"].values())
            validators = list(self._d["validators"].values())
            reserves = list(self._d["reserves"].values())
        ratios = [r["reserve_ratio"] for r in reserves
                  if r["reserve_ratio"] is not None]
        return {
            "reserve_ratio": min(ratios) if ratios else 1.0,
            "stuck_count": sum(1 for a in anomalies
                               if a["type"] == "stuck_transfer"),
            "offline_validators": sum(
                1 for v in validators if v["status"] in ("offline", "jailed")),
            "failed_count": sum(1 for t in transfers
                                if t["status"] == "failed"),
            "pending_count": sum(1 for t in transfers
                                 if t["status"] not in TERMINAL),
            "amount_spike_count": sum(1 for a in anomalies
                                      if a["type"] == "amount_spike"),
        }

    def evaluate_alerts(self, now=None):
        """Evaluate enabled rules; open an incident per firing rule.

        An already-open/acknowledged incident for the same rule is not
        duplicated. Returns the incidents created by this evaluation.
        """
        now_dt = parse_time(now, "now") if now is not None \
            else datetime.now(timezone.utc)
        metrics = self._metric_values(now_dt)
        created = []
        with self.store.lock:
            open_rules = {i["rule_id"] for i in self._d["incidents"].values()
                          if i["status"] in ("open", "acknowledged")}
            for rule in sorted(self._d["alert_rules"].values(),
                               key=lambda r: r["id"]):
                if not rule["enabled"] or rule["id"] in open_rules:
                    continue
                value = metrics[rule["metric"]]
                if _compare(value, rule["operator"], rule["threshold"]):
                    incident = {
                        "id": self._next_id("incident", "inc"),
                        "rule_id": rule["id"],
                        "metric": rule["metric"],
                        "observed": value,
                        "operator": rule["operator"],
                        "threshold": rule["threshold"],
                        "severity": rule["severity"],
                        "status": "open",
                        "created_at": iso(now_dt),
                        "updated_at": iso(now_dt),
                        "notes": [],
                        "detail": rule["description"] or
                        f"{rule['metric']}={value} {rule['operator']} "
                        f"{rule['threshold']}",
                    }
                    self._d["incidents"][incident["id"]] = incident
                    created.append(copy.deepcopy(incident))
            if created:
                self.store.save()
        return {"metrics": metrics, "incidents_created": created}

    def list_incidents(self, status=None):
        if status is not None:
            req_choice(status, "status", INCIDENT_STATUSES)
        with self.store.lock:
            items = sorted(self._d["incidents"].values(),
                           key=lambda i: (i["created_at"], i["id"]),
                           reverse=True)
            return [copy.deepcopy(i) for i in items
                    if status is None or i["status"] == status]

    def update_incident(self, incident_id, payload):
        p = self._payload(payload)
        status = p.get("status")
        if status is not None:
            req_choice(status, "status", INCIDENT_STATUSES)
        note = opt_str(p.get("note"), "note", "", 500)
        if status is None and not note:
            raise ValidationError("provide status and/or note")
        with self.store.lock:
            inc = self._d["incidents"].get(incident_id)
            if not inc:
                raise NotFoundError(f"incident {incident_id} not found")
            if inc["status"] == "resolved" and status not in (None, "resolved"):
                raise ConflictError("a resolved incident cannot be reopened; "
                                    "alert evaluation will open a new one")
            if status is not None:
                inc["status"] = status
            if note:
                inc["notes"].append(
                    {"at": iso(datetime.now(timezone.utc)), "note": note})
            inc["updated_at"] = iso(datetime.now(timezone.utc))
            self.store.save()
            return copy.deepcopy(inc)

    # -- analytics ------------------------------------------------------------
    def analytics(self, now=None):
        now_dt = parse_time(now, "now") if now is not None \
            else datetime.now(timezone.utc)
        with self.store.lock:
            transfers = copy.deepcopy(list(self._d["transfers"].values()))
            validators = copy.deepcopy(list(self._d["validators"].values()))
            reserves = self.list_reserves()
            incidents = copy.deepcopy(list(self._d["incidents"].values()))
            chains = len(self._d["chains"])
            routes = copy.deepcopy(list(self._d["routes"].values()))
        by_status, by_route, volume_by_token = {}, {}, {}
        durations = []
        for t in transfers:
            by_status[t["status"]] = by_status.get(t["status"], 0) + 1
            by_route[t["route_id"]] = by_route.get(t["route_id"], 0) + 1
            volume_by_token[t["token"]] = round(
                volume_by_token.get(t["token"], 0) + t["amount"], 8)
            if t["completed_at"]:
                durations.append(
                    (parse_time(t["completed_at"])
                     - parse_time(t["created_at"])).total_seconds())
        completed = by_status.get("completed", 0)
        failed = by_status.get("failed", 0)
        terminal = completed + failed
        anomalies = self.detect_anomalies(now_dt)
        return {
            "simulated_data": True,
            "chains": chains,
            "routes": len(routes),
            "routes_enabled": sum(1 for r in routes if r["enabled"]),
            "transfers": len(transfers),
            "transfers_by_status": by_status,
            "transfers_by_route": by_route,
            "volume_by_token": volume_by_token,
            "pending": sum(1 for t in transfers if t["status"] not in TERMINAL),
            "completion_rate": round(completed / terminal, 4) if terminal else None,
            "avg_completion_seconds": round(statistics.mean(durations), 2)
            if durations else None,
            "stuck_transfers": sum(1 for a in anomalies
                                   if a["type"] == "stuck_transfer"),
            "anomalies": len(anomalies),
            "validators": len(validators),
            "validators_by_status": {
                s: sum(1 for v in validators if v["status"] == s)
                for s in sorted(VALIDATOR_STATUSES)},
            "reserves": reserves,
            "incidents_open": sum(1 for i in incidents
                                  if i["status"] == "open"),
            "incidents_by_severity": {
                s: sum(1 for i in incidents if i["severity"] == s)
                for s in sorted(SEVERITIES)},
        }
