import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .config import Config
from .errors import BridgeError, ValidationError
from .service import BridgeService
from .store import JsonStore

log = logging.getLogger("bridge_monitor.server")
WEB = Path(__file__).parent / "web" / "index.html"
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")


def make_handler(svc, config):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BridgeMonitor/1.0"

        def log_message(self, fmt, *args):
            log.info("%s - %s", self.address_string(), fmt % args)

        def _send(self, code, body, ctype="application/json"):
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ValidationError("invalid Content-Length")
            if n < 0 or n > config.max_body_bytes:
                raise ValidationError("request body too large")
            if n == 0:
                return {}
            try:
                return json.loads(self.rfile.read(n))
            except json.JSONDecodeError:
                raise ValidationError("body must be valid JSON")

        @staticmethod
        def _obj(d):
            if not isinstance(d, dict):
                raise ValidationError("request body must be a JSON object")
            return d

        def do_GET(self):
            u = urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            q = parse_qs(u.query)
            one = lambda k: q.get(k, [None])[0]
            try:
                if path == "/":
                    return self._send(200, WEB.read_bytes(),
                                      "text/html; charset=utf-8")
                if path == "/health":
                    return self._send(200, {"status": "ok", **svc.analytics()})
                if path == "/api/analytics":
                    return self._send(200, svc.analytics())
                if path == "/api/chains":
                    return self._send(200, svc.list_chains())
                if path == "/api/routes":
                    return self._send(200, svc.list_routes())
                if path == "/api/transfers":
                    raw_limit = one("limit")
                    try:
                        limit = int(raw_limit) if raw_limit else 200
                    except ValueError:
                        raise ValidationError("limit must be an integer")
                    return self._send(200, svc.list_transfers(
                        one("status"), one("route_id"), limit))
                if path == "/api/validators":
                    return self._send(200, svc.list_validators(one("status")))
                if path == "/api/reserves":
                    return self._send(200, svc.list_reserves())
                if path == "/api/anomalies":
                    return self._send(200, svc.detect_anomalies())
                if path == "/api/alert-rules":
                    return self._send(200, svc.list_alert_rules())
                if path == "/api/incidents":
                    return self._send(200, svc.list_incidents(one("status")))
                parts = [unquote(x) for x in path.split("/")]
                if len(parts) == 4 and parts[1:3] == ["api", "transfers"]:
                    return self._send(200, svc.get_transfer(parts[3]))
                return self._send(404, {"error": "not found", "path": path})
            except BridgeError as e:
                return self._send(e.status, {"error": str(e)})
            except Exception:
                log.exception("unhandled")
                return self._send(500, {"error": "internal error"})

        def do_POST(self):
            path = urlparse(self.path).path.rstrip("/") or "/"
            try:
                d = self._obj(self._body())
                parts = [unquote(x) for x in path.split("/")]
                if path == "/api/chains":
                    return self._send(201, svc.add_chain(d))
                if path == "/api/routes":
                    return self._send(201, svc.add_route(d))
                if path == "/api/transfers":
                    return self._send(201, svc.create_transfer(d))
                if path == "/api/validators":
                    return self._send(201, svc.upsert_validator(d))
                if path == "/api/reserves":
                    return self._send(201, svc.upsert_reserve(d))
                if path == "/api/alert-rules":
                    return self._send(201, svc.add_alert_rule(d))
                if path == "/api/alerts/evaluate":
                    return self._send(200, svc.evaluate_alerts(d.get("now")))
                if len(parts) == 5 and parts[1:3] == ["api", "transfers"] \
                        and parts[4] == "advance":
                    return self._send(200, svc.advance_transfer(parts[3], d))
                if len(parts) == 5 and parts[1:3] == ["api", "routes"] \
                        and parts[4] == "enabled":
                    return self._send(200, svc.set_route_enabled(
                        parts[3], d.get("enabled")))
                if len(parts) == 5 and parts[1:3] == ["api", "incidents"] \
                        and parts[4] == "update":
                    return self._send(200, svc.update_incident(parts[3], d))
                return self._send(404, {"error": "not found", "path": path})
            except BridgeError as e:
                return self._send(e.status, {"error": str(e)})
            except Exception:
                log.exception("unhandled")
                return self._send(500, {"error": "internal error"})

    return Handler


def serve(config=None, seed=False):
    config = config or Config.from_env()
    svc = BridgeService(JsonStore(config.data_path), config.stuck_multiplier,
                        config.reserve_warning_ratio,
                        config.reserve_critical_ratio)
    if seed:
        from .demo_data import seed_demo
        print("Demo seed (simulated):",
              json.dumps(seed_demo(svc)["analytics"]))
    httpd = ThreadingHTTPServer((config.host, config.port),
                                make_handler(svc, config))
    print(f"Bridge monitor on http://{config.host}:{config.port}  "
          "(Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
