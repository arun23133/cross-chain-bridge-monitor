import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from bridge_monitor.config import Config
from bridge_monitor.demo_data import seed_demo
from bridge_monitor.server import make_handler
from bridge_monitor.service import BridgeService
from bridge_monitor.store import JsonStore


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.svc = BridgeService(JsonStore())
        seed_demo(cls.svc)
        cls.config = Config(port=0, max_body_bytes=4096)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                        make_handler(cls.svc, cls.config))
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def call(self, method, path, payload=None, raw=None):
        data = raw if raw is not None else (
            json.dumps(payload).encode() if payload is not None else None)
        req = urllib.request.Request(self.base + path, data=data,
                                     method=method,
                                     headers={"Content-Type":
                                              "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode()

    def test_health_and_security_headers(self):
        status, headers, body = self.call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "ok")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("frame-ancestors 'none'",
                      headers["Content-Security-Policy"])

    def test_ui_served_with_escaping_helper(self):
        status, _, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("const esc =", body)
        self.assertIn("Simulated demo data", body)

    def test_create_and_advance_transfer_via_api(self):
        status, _, body = self.call("POST", "/api/transfers", {
            "route_id": "eth-l2-usdc", "amount": 42,
            "sender": "<script>alert(1)</script>", "recipient": "bob"})
        self.assertEqual(status, 201)
        tid = json.loads(body)["id"]
        status, _, body = self.call(
            "POST", f"/api/transfers/{tid}/advance",
            {"status": "source_confirmed"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "source_confirmed")
        status, _, body = self.call("GET", f"/api/transfers/{tid}")
        self.assertEqual(json.loads(body)["sender"],
                         "<script>alert(1)</script>")  # stored raw, UI escapes

    def test_illegal_transition_is_409(self):
        _, _, body = self.call("POST", "/api/transfers", {
            "route_id": "eth-l2-usdc", "amount": 1, "sender": "a",
            "recipient": "b"})
        tid = json.loads(body)["id"]
        status, _, _ = self.call("POST", f"/api/transfers/{tid}/advance",
                                 {"status": "completed"})
        self.assertEqual(status, 409)

    def test_validation_error_is_422_and_not_found_404(self):
        status, _, _ = self.call("POST", "/api/transfers", {
            "route_id": "eth-l2-usdc", "amount": -5, "sender": "a",
            "recipient": "b"})
        self.assertEqual(status, 422)
        status, _, _ = self.call("GET", "/api/transfers/xfer-9999")
        self.assertEqual(status, 404)
        status, _, _ = self.call("GET", "/api/nope")
        self.assertEqual(status, 404)

    def test_nan_literal_rejected(self):
        status, _, _ = self.call(
            "POST", "/api/transfers",
            raw=b'{"route_id":"eth-l2-usdc","amount":NaN,'
                b'"sender":"a","recipient":"b"}')
        self.assertEqual(status, 422)

    def test_oversized_body_rejected(self):
        status, _, _ = self.call("POST", "/api/transfers",
                                 raw=b"x" * 5000)
        self.assertEqual(status, 422)

    def test_non_object_body_rejected(self):
        status, _, _ = self.call("POST", "/api/transfers", raw=b"[1,2]")
        self.assertEqual(status, 422)

    def test_anomalies_incidents_and_evaluate_endpoints(self):
        status, _, body = self.call("GET", "/api/anomalies")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body))
        status, _, body = self.call("POST", "/api/alerts/evaluate", {})
        self.assertEqual(status, 200)
        self.assertIn("metrics", json.loads(body))
        status, _, body = self.call("GET", "/api/incidents?status=open")
        self.assertEqual(status, 200)
        self.assertTrue(all(i["status"] == "open" for i in json.loads(body)))

    def test_routes_validators_reserves_endpoints(self):
        for path in ("/api/chains", "/api/routes", "/api/validators",
                     "/api/reserves", "/api/alert-rules", "/api/analytics"):
            status, _, body = self.call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertTrue(json.loads(body), path)


if __name__ == "__main__":
    unittest.main()
