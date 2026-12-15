"""Runs the activity consumer Lambda exactly as embedded in activity.yaml, against a fake DynamoDB."""

import json
import re
import sys
import types
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[2] / "infra/aws-academy/learner-lab/activity.yaml"


def lambda_source():
    text = TEMPLATE.read_text(encoding="utf-8")
    block = text.split("ZipFile: |\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines)


class Canceled(Exception):
    def __init__(self, codes):
        super().__init__("canceled")
        self.response = {"CancellationReasons": [{"Code": c} for c in codes]}


class FakeDynamo:
    def __init__(self, fail_ids=()):
        self.items = {}
        self.fail_ids = set(fail_ids)
        self.exceptions = types.SimpleNamespace(TransactionCanceledException=Canceled)

    def transact_write_items(self, TransactItems):
        guard, entry = (t["Put"]["Item"] for t in TransactItems)
        event_id = guard["pk"]["S"].removeprefix("event#")
        if event_id in self.fail_ids:
            raise RuntimeError("throttled")
        if (guard["pk"]["S"], "seen") in self.items:
            raise Canceled(["ConditionalCheckFailed", "None"])
        self.items[(guard["pk"]["S"], "seen")] = guard
        self.items[(entry["pk"]["S"], entry["sk"]["S"])] = entry


def record(message_id, body, sent="1765782000000"):
    return {"messageId": message_id, "body": body, "attributes": {"SentTimestamp": sent}}


class ActivityConsumerTest(unittest.TestCase):
    def setUp(self):
        self.module = types.ModuleType("activity_consumer")
        # The Lambda runtime ships boto3; this unit job does not, and the fake client replaces it anyway.
        sys.modules.setdefault("boto3", types.ModuleType("boto3"))
        exec(compile(lambda_source(), "activity_consumer", "exec"), self.module.__dict__)  # noqa: S102
        self.fake = FakeDynamo()
        self.module._client = self.fake
        self.env = {"ACTIVITY_TABLE": "ActivityLog"}
        import os

        self._old = os.environ.get("ACTIVITY_TABLE")
        os.environ.update(self.env)

    def tearDown(self):
        import os

        if self._old is None:
            os.environ.pop("ACTIVITY_TABLE", None)

    def logs(self):
        return [v for (pk, sk), v in self.fake.items.items() if sk != "seen"]

    def test_raw_delivery_is_recorded_with_ids_only(self):
        out = self.module.handler({"Records": [record("m1", json.dumps({"event_id": "e1", "kind": "document"}))]})
        self.assertEqual(out, {"batchItemFailures": []})
        (entry,) = self.logs()
        self.assertEqual(entry["pk"]["S"], "kind#document")
        self.assertTrue(re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:.]+Z#e1", entry["sk"]["S"]))
        self.assertEqual(set(entry), {"pk", "sk", "event_id", "kind", "sent_at", "recorded_at"})

    def test_sns_envelope_and_org_and_actor(self):
        inner = json.dumps({"event_id": "e2", "kind": "document", "org_id": "council", "actor_id": "u1"})
        body = json.dumps({"TopicArn": "arn:aws:sns:x", "Message": inner})
        self.module.handler({"Records": [record("m2", body)]})
        (entry,) = self.logs()
        self.assertEqual(entry["pk"]["S"], "org#council")
        self.assertEqual(entry["actor_id"]["S"], "u1")

    def test_duplicate_delivery_writes_once_and_is_not_retried(self):
        body = json.dumps({"event_id": "e3", "kind": "document"})
        self.module.handler({"Records": [record("m3", body)]})
        out = self.module.handler({"Records": [record("m3-copy", body, sent="1765782009999")]})
        self.assertEqual(out, {"batchItemFailures": []})
        self.assertEqual(len(self.logs()), 1)

    def test_malformed_and_failed_messages_stay_in_queue(self):
        self.fake.fail_ids = {"e5"}
        out = self.module.handler({"Records": [
            record("bad-json", "not json"),
            record("no-kind", json.dumps({"event_id": "e4"})),
            record("throttled", json.dumps({"event_id": "e5", "kind": "document"})),
            record("ok", json.dumps({"event_id": "e6", "kind": "document"})),
        ]})
        self.assertEqual({f["itemIdentifier"] for f in out["batchItemFailures"]}, {"bad-json", "no-kind", "throttled"})
        self.assertEqual([e["event_id"]["S"] for e in self.logs()], ["e6"])


if __name__ == "__main__":
    unittest.main()
