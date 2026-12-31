import argparse
import json
import os
import sys

from .config import Config
from .demo_data import seed_demo
from .errors import BridgeError
from .server import serve
from .service import BridgeService
from .store import JsonStore


def _svc(args):
    return BridgeService(JsonStore(args.data))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="bridge-monitor",
        description="Cross-chain bridge monitoring/risk platform "
                    "(simulated demo data; no live chain connection)")
    parser.add_argument("--data",
                        default=os.getenv("BRIDGE_DATA", "data/bridge.json"),
                        help="JSON persistence file")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="seed labelled simulated demo data and report")
    p_serve = sub.add_parser("serve", help="run API + web UI")
    p_serve.add_argument("--host", default=os.getenv("BRIDGE_HOST", "127.0.0.1"))
    p_serve.add_argument("--port", type=int,
                         default=int(os.getenv("BRIDGE_PORT", "8773")))
    p_serve.add_argument("--seed-demo", action="store_true")
    sub.add_parser("analytics")
    sub.add_parser("routes")
    sub.add_parser("anomalies")
    sub.add_parser("check", help="evaluate alert rules, print incidents")
    p_tr = sub.add_parser("transfers")
    p_tr.add_argument("--status")
    p_create = sub.add_parser("create-transfer")
    p_create.add_argument("json", help="JSON object, e.g. "
                          '\'{"route_id":"eth-l2-usdc","amount":100,'
                          '"sender":"a","recipient":"b"}\'')
    p_adv = sub.add_parser("advance")
    p_adv.add_argument("transfer_id")
    p_adv.add_argument("status")
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            serve(Config(host=args.host, port=args.port,
                         data_path=args.data), seed=args.seed_demo)
            return 0
        svc = _svc(args)
        if args.command == "demo":
            result = seed_demo(svc)
            print("SIMULATED demo data (no live chains).")
            print(f"Seeded: {result['seeded']}  "
                  f"Incidents created: {result.get('incidents_created', 0)}")
            print("Anomalies:")
            for a in svc.detect_anomalies():
                print(f"  [{a['severity']}] {a['type']}: {a['detail']}")
            print("Analytics:", json.dumps(result["analytics"]))
        elif args.command == "analytics":
            print(json.dumps(svc.analytics(), indent=2))
        elif args.command == "routes":
            for r in svc.list_routes():
                print(f"{r['id']}: {r['source_chain']} -> "
                      f"{r['destination_chain']} {r['token']} "
                      f"fee={r['fee_bps']}bps enabled={r['enabled']}")
        elif args.command == "anomalies":
            print(json.dumps(svc.detect_anomalies(), indent=2))
        elif args.command == "check":
            print(json.dumps(svc.evaluate_alerts(), indent=2))
        elif args.command == "transfers":
            for t in svc.list_transfers(status=args.status):
                print(f"{t['id']} {t['route_id']} {t['amount']} {t['token']} "
                      f"{t['status']}")
        elif args.command == "create-transfer":
            try:
                payload = json.loads(args.json)
            except json.JSONDecodeError as exc:
                print(f"error: invalid JSON: {exc}", file=sys.stderr)
                return 2
            print(json.dumps(svc.create_transfer(payload), indent=2))
        elif args.command == "advance":
            print(json.dumps(
                svc.advance_transfer(args.transfer_id,
                                     {"status": args.status}), indent=2))
    except BridgeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
