"""Check the AWS Academy scaling demo helpers without contacting AWS."""

import importlib.util
import json
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "infra" / "aws-academy"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


demo = load("scaling-demo")
evidence = load("scaling-evidence")


class Origins(unittest.TestCase):
    def test_accepted(self):
        cases = {
            "https://a1b2c3d4e5.execute-api.us-east-1.amazonaws.com": ("api-gateway", 443, True),
            "https://a1b2c3d4e5.execute-api.us-west-2.amazonaws.com/": ("api-gateway", 443, True),
            "https://d111111abcdef8.cloudfront.net": ("cloudfront", 443, True),
            "http://127.0.0.1:18080": ("local-rehearsal", 18080, False),
            "http://localhost:8080/": ("local-rehearsal", 8080, False),
        }
        for origin, (kind, port, secure) in cases.items():
            with self.subTest(origin=origin):
                target = demo.parse_origin(origin)
                self.assertEqual((target.kind, target.port, target.secure), (kind, port, secure))

    def test_rejected(self):
        for origin in [
            "http://a1b2c3d4e5.execute-api.us-east-1.amazonaws.com",
            "https://a1b2c3d4e5.execute-api.us-east-1.amazonaws.com/index.html",
            "https://A1B2C3D4E5.execute-api.us-east-1.amazonaws.com",
            "https://a1b2c3d4e5.execute-api.us-east-1.amazonaws.com.evil.example",
            "https://example.com",
            "http://10.0.0.1:8080",
            "https://127.0.0.1:8080",
            "http://127.0.0.1:0",
            "http://127.0.0.1:99999",
        ]:
            with self.subTest(origin=origin):
                self.assertIsNone(demo.parse_origin(origin))


class Server:
    def __init__(self, status=200, delay=0.0):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(handler):
                time.sleep(delay)
                body = b"<!doctype html>ok"
                handler.send_response(status)
                handler.send_header("Content-Length", str(len(body)))
                handler.end_headers()
                handler.wfile.write(body)
                self.count += 1

            def log_message(handler, *args):
                pass

        self.count = 0
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return demo.parse_origin(f"http://127.0.0.1:{self.httpd.server_address[1]}")

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class Load(unittest.TestCase):
    def run_load(self, target, **kwargs):
        lines = []
        code = demo.run(target, out=lambda line, flush=False: lines.append(line), **kwargs)
        return code, lines

    def test_rate_holds_when_each_request_is_slower_than_the_interval(self):
        with Server(delay=0.6) as target:
            code, lines = self.run_load(target, rate=5, minutes=2, period=2.0)
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 2)
        for line in lines:
            sent = int(line.split("http_200=")[1].split()[0])
            self.assertGreaterEqual(sent, 9, line)
            self.assertLessEqual(sent, 11, line)
            self.assertIn("failures=0", line)

    def test_failures_stop_the_run(self):
        with Server(status=503) as target:
            code, lines = self.run_load(target, rate=10, minutes=3, period=1.5)
        self.assertEqual(code, 1)
        self.assertIn("stopping", lines[-1])


NOW = datetime(2026, 12, 11, 5, 0, tzinfo=UTC)


def fake_aws(*args):
    command = args[:2]
    if command == ("cloudformation", "describe-stacks"):
        outputs = {
            "AutoScalingGroupName": "yeonieum-compute-AppFleet-1",
            "LoadBalancerMetricDimension": "app/internal/abc",
            "TargetGroupMetricDimension": "targetgroup/app/def",
            "AppTargetGroupArn": "arn:aws:elasticloadbalancing:us-east-1:123456789012:targetgroup/app/def",
        }
        return {"Stacks": [{"Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in outputs.items()]}]}
    if command == ("autoscaling", "describe-policies"):
        return {
            "ScalingPolicies": [
                {
                    "PolicyType": "TargetTrackingScaling",
                    "TargetTrackingConfiguration": {"TargetValue": 120.0},
                    "Alarms": [
                        {"AlarmName": "TargetTracking-g-AlarmHigh-1"},
                        {"AlarmName": "TargetTracking-g-AlarmLow-2"},
                    ],
                }
            ]
        }
    if command == ("cloudwatch", "describe-alarm-history"):
        name = args[args.index("--alarm-name") + 1]
        if "High" not in name:
            return {"AlarmHistoryItems": []}
        return {
            "AlarmHistoryItems": [
                {
                    "Timestamp": "2026-12-11T04:34:10.000Z",
                    "AlarmName": name,
                    "HistorySummary": "Alarm updated from OK to ALARM",
                }
            ]
        }
    if command == ("autoscaling", "describe-scaling-activities"):
        return {
            "Activities": [
                {
                    "StartTime": "2026-12-11T04:34:40+00:00",
                    "EndTime": "2026-12-11T04:35:20+00:00",
                    "StatusCode": "Successful",
                    "Description": "Launching a new EC2 instance: i-0abc",
                    "Cause": "At 2026-12-11T04:34:30Z a monitor alarm TargetTracking-g-AlarmHigh-1 in state ALARM "
                    "triggered policy p changing the desired capacity from 1 to 2.",
                },
                {
                    "StartTime": "2026-12-11T04:50:00+00:00",
                    "StatusCode": "Successful",
                    "Description": "Launching",
                    "Cause": "At 2026-12-11T04:50:00Z a user request update of AutoScalingGroup constraints "
                    "changing the desired capacity from 2 to 3.",
                },
                {"StartTime": "2026-12-10T01:00:00+00:00", "StatusCode": "Successful", "Cause": "old"},
            ]
        }
    if command == ("autoscaling", "describe-auto-scaling-groups"):
        return {
            "AutoScalingGroups": [
                {
                    "DesiredCapacity": 2,
                    "MinSize": 1,
                    "MaxSize": 2,
                    "Instances": [
                        {"InstanceId": "i-0a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                        {"InstanceId": "i-0b", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                    ],
                }
            ]
        }
    if command == ("elbv2", "describe-target-health"):
        return {
            "TargetHealthDescriptions": [
                {"Target": {"Id": "i-0a"}, "TargetHealth": {"State": "healthy"}},
                {"Target": {"Id": "i-0b"}, "TargetHealth": {"State": "healthy"}},
            ]
        }
    if command == ("cloudwatch", "get-metric-data"):
        queries = json.loads(args[args.index("--metric-data-queries") + 1])
        assert [q["Id"] for q in queries] == ["requests_per_target", "healthy_targets", "desired", "in_service"]
        stamps = ["2026-12-11T04:33:00Z", "2026-12-11T04:34:00Z"]
        values = {
            "requests_per_target": [238.0, 241.0],
            "healthy_targets": [1.0, 1.0],
            "desired": [1.0, 2.0],
            "in_service": [1.0, 1.0],
        }
        return {
            "MetricDataResults": [{"Id": key, "Timestamps": stamps, "Values": vals} for key, vals in values.items()]
        }
    raise AssertionError(args)


class Evidence(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(evidence.classify("a monitor alarm X in state ALARM triggered policy Y"), "scaling policy")
        self.assertEqual(evidence.classify("a user request update"), "manual change (exclude)")
        self.assertEqual(evidence.classify("an instance refresh started"), "instance refresh (exclude)")
        self.assertEqual(
            evidence.classify("an instance was taken out of service in response to an ELB health check"),
            "health replacement (exclude)",
        )

    def test_summary_masks_accounts_and_labels_manual_activity(self):
        data = evidence.collect(fake_aws, "yeonieum-compute", NOW - timedelta(minutes=60), NOW)
        text = evidence.render(data)
        self.assertNotIn("123456789012", text)
        self.assertIn("| 2026-12-11 04:33 | 238 | 1 | 1 | 1 |", text)
        self.assertIn("| 2026-12-11 04:34 | 241 | 1 | 2 | 1 |", text)
        self.assertIn("Alarm updated from OK to ALARM", text)
        self.assertIn("**Successful**, scaling policy", text)
        self.assertIn("manual change (exclude)", text)
        self.assertNotIn("old", text.split("## Scaling activities")[1].split("## State")[0])
        self.assertIn("ALB targets: 2 healthy of 2", text)
        self.assertIn("Target tracking value: 120", text)

    def test_main_writes_masked_files_into_a_new_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "evidence"
            self.assertEqual(evidence.main([str(output)], call=fake_aws), 0)
            self.assertNotIn("123456789012", (output / "evidence.json").read_text(encoding="utf-8"))
            self.assertTrue((output / "summary.md").is_file())
            with self.assertRaises(FileExistsError):
                evidence.main([str(output)], call=fake_aws)


if __name__ == "__main__":
    unittest.main()
