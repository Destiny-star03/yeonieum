"""Document notifications through the outbox, SNS and the notify SQS queue (fake AWS clients)."""

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_documents import ORIGIN, metadata, sign_in, upload
from test_notifications import inbox

from yeonieum.core.database import connect, transaction
from yeonieum.core.outbox import Outbox
from yeonieum.main import create_app

TOPIC = "arn:aws:sns:us-east-1:000000000000:yeonieum-events"
QUEUE = "https://sqs.us-east-1.amazonaws.com/000000000000/notify"
CLOCK = datetime(datetime.now(timezone.utc).year, 6, 1, tzinfo=timezone.utc)


class FakeQueue:
    def __init__(self):
        self.visible, self.deleted, self.count = [], [], 0
        self.lock = threading.Lock()

    def deliver(self, body):
        with self.lock:
            self.count += 1
            self.visible.append(
                {"MessageId": str(self.count), "ReceiptHandle": f"r{self.count}", "Body": body}
            )

    def receive_message(self, QueueUrl, MaxNumberOfMessages, WaitTimeSeconds):
        assert QueueUrl == QUEUE and MaxNumberOfMessages <= 10
        with self.lock:
            batch, self.visible = self.visible[:MaxNumberOfMessages], self.visible[MaxNumberOfMessages:]
        if not batch and WaitTimeSeconds:
            time.sleep(0.05)  # stands in for long polling
        return {"Messages": batch}

    def delete_message(self, QueueUrl, ReceiptHandle):
        assert QueueUrl == QUEUE
        self.deleted.append(ReceiptHandle)


class FakeTopic:
    """SNS with raw message delivery to one SQS subscription."""

    def __init__(self, queue, failures=0, delay=0.0):
        self.queue, self.failures, self.delay, self.sent = queue, failures, delay, []

    def publish(self, TopicArn, Message, MessageAttributes):
        assert TopicArn == TOPIC
        time.sleep(self.delay)
        if self.failures:
            self.failures -= 1
            raise ConnectionError("synthetic network failure")
        self.sent.append(Message)
        self.queue.deliver(Message)


def queued_app(tmp_path, **topic_options):
    queue = FakeQueue()
    topic = FakeTopic(queue, **topic_options)
    app = create_app(tmp_path / "queued.sqlite3", lambda: CLOCK, event_clients=(topic, TOPIC, queue, QUEUE))
    return app, topic, queue


def test_document_upload_notifies_only_after_the_queue_delivers_it(tmp_path):
    app, topic, queue = queued_app(tmp_path)
    outbox = app.state.outbox
    with TestClient(app, headers=ORIGIN) as client:
        sign_in(client)
        ident = upload(client, metadata=metadata(title="정기총회 안건", audience="organization"))
        upload(client, metadata=metadata(title="개인 메모", audience="private"))
        sign_in(client, "student-rep")
        assert inbox(client) == []

        assert outbox.publish_pending() == 2
        assert outbox.publish_pending() == 0
        # Messages carry ids only; titles and sharing settings stay in the database.
        assert all("정기총회" not in body and "private" not in body for body in topic.sent)
        assert {json.loads(body)["kind"] for body in topic.sent} == {"document.notify"}

        assert outbox.consume_once(wait_seconds=0) == 2
        [notice] = inbox(client)
        assert notice["target"]["id"] == ident and notice["title"] == "정기총회 안건"

        # SQS may deliver a message twice. The second delivery is acknowledged without a new alert.
        queue.deliver(topic.sent[0])
        queue.deliver(topic.sent[1])
        assert outbox.consume_once(wait_seconds=0) == 2
        assert len(inbox(client)) == 1
        sign_in(client)
        assert inbox(client) == []


def test_background_workers_deliver_without_manual_steps(tmp_path):
    app, topic, _ = queued_app(tmp_path)
    outbox = app.state.outbox
    outbox.workers = True
    with TestClient(app, headers=ORIGIN) as client:
        outbox.start()
        try:
            sign_in(client)
            upload(client, metadata=metadata(title="자동 전달 자료", audience="organization"))
            sign_in(client, "student-rep")
            deadline = time.monotonic() + 10
            while not inbox(client) and time.monotonic() < deadline:
                time.sleep(0.1)
            assert [item["title"] for item in inbox(client)] == ["자동 전달 자료"]
            assert len(topic.sent) == 1
        finally:
            outbox.stop()


def test_sharing_change_through_the_queue_alerts_new_readers_only(tmp_path):
    app, _, _ = queued_app(tmp_path)
    outbox = app.state.outbox
    with TestClient(app, headers=ORIGIN) as client:
        sign_in(client)
        private = upload(client, metadata=metadata(title="개인 초안", audience="private"))
        response = client.post(
            f"/api/documents/{private}/metadata",
            json={"metadata": metadata(title="공유한 초안", audience="organization"), "expected_revision": 1},
        )
        assert response.status_code == 200, response.text
        outbox.publish_pending()
        outbox.consume_once(wait_seconds=0)
        sign_in(client, "student-rep")
        assert [item["title"] for item in inbox(client)] == ["공유한 초안"]
        sign_in(client, "student-other")
        assert inbox(client) == []


def test_failures_leave_work_for_a_retry(tmp_path):
    app, topic, queue = queued_app(tmp_path, failures=1)
    outbox = app.state.outbox
    with TestClient(app, headers=ORIGIN) as client:
        sign_in(client)
        upload(client, metadata=metadata(title="재시도 자료", audience="organization"))
        with pytest.raises(ConnectionError):
            outbox.publish_pending()
        assert topic.sent == [] and unpublished(app) == 1
        assert outbox.publish_pending() == 1 and unpublished(app) == 0

        handler = outbox.handlers["document.notify"]
        outbox.handlers["document.notify"] = lambda *args: (_ for _ in ()).throw(RuntimeError("boom"))
        queue.deliver("not json")
        assert outbox.consume_once(wait_seconds=0) == 0
        assert queue.deleted == []
        outbox.handlers["document.notify"] = handler

        # Both messages come back after the visibility timeout; only the valid one is acknowledged.
        queue.deliver(topic.sent[0])
        queue.deliver("not json")
        assert outbox.consume_once(wait_seconds=0) == 1
        sign_in(client, "student-rep")
        assert [item["title"] for item in inbox(client)] == ["재시도 자료"]


def unpublished(app):
    conn = connect(app.state.outbox.database)
    try:
        return conn.execute("SELECT count(*) FROM outbox_events WHERE published_at IS NULL").fetchone()[0]
    finally:
        conn.close()


def test_topic_and_queue_are_configured_together(tmp_path):
    with pytest.raises(RuntimeError):
        Outbox(tmp_path / "x.sqlite3", connect, transaction, lambda: CLOCK, {}, sns=object(), topic_arn=TOPIC)
    local = Outbox(tmp_path / "x.sqlite3", connect, transaction, lambda: CLOCK, {})
    assert not local.queued
    local.start()
    assert local._threads == []


def test_queue_path_on_postgresql_publishes_each_event_once(monkeypatch, tmp_path):
    conninfo = os.environ.get("YEONIEUM_TEST_POSTGRES_URL")
    if not conninfo:
        pytest.skip("Requires YEONIEUM_TEST_POSTGRES_URL for a disposable PostgreSQL database.")
    schema = "test_" + uuid4().hex
    with psycopg.connect(conninfo, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            monkeypatch.setenv(
                "YEONIEUM_DATABASE_URL", make_conninfo(conninfo, options=f"-csearch_path={schema}")
            )
            monkeypatch.setenv("YEONIEUM_STORAGE_ROOT", str(tmp_path / "uploads"))
            monkeypatch.delenv("YEONIEUM_POSTGRES_PASSWORD_FILE", raising=False)
            monkeypatch.setenv("YEONIEUM_MODE", "local-demo")
            queue = FakeQueue()
            topic = FakeTopic(queue, delay=0.05)
            app = create_app(
                clock=lambda: CLOCK, external_sync=False, event_clients=(topic, TOPIC, queue, QUEUE)
            )
            outbox = app.state.outbox
            with TestClient(app, headers=ORIGIN) as client:
                sign_in(client)
                for number in range(3):
                    upload(
                        client,
                        content=f"synthetic {number}".encode(),
                        metadata=metadata(title=f"총회 자료 {number}", audience="organization"),
                    )
                # Two instances publish at once; row locks keep each event to one message.
                with ThreadPoolExecutor(2) as pool:
                    counts = list(pool.map(lambda _: outbox.publish_pending(limit=10), range(2)))
                assert sum(counts) == 3 and len(topic.sent) == 3
                assert outbox.consume_once(wait_seconds=0) == 3
                sign_in(client, "student-rep")
                assert {item["title"] for item in inbox(client)} == {f"총회 자료 {n}" for n in range(3)}
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_sandbox_reads_the_topic_and_queue_from_the_environment(monkeypatch, tmp_path):
    for key, value in {
        "YEONIEUM_MODE": "sandbox",
        "YEONIEUM_PUBLIC_ORIGIN": "https://a1b2c3d4e5.execute-api.us-east-1.amazonaws.com",
        "YEONIEUM_DATABASE_URL": "host=127.0.0.1 dbname=unused",
        "YEONIEUM_STORAGE_ROOT": str(tmp_path),
        "YEONIEUM_S3_BUCKET": "files",
        "YEONIEUM_DYNAMODB_TABLE": "calendar",
        "AWS_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("YEONIEUM_EVENTS_TOPIC_ARN", raising=False)
    monkeypatch.delenv("YEONIEUM_NOTIFY_QUEUE_URL", raising=False)
    # Releases started from an older compute stack have neither value and keep direct delivery.
    assert not create_app(external_sync=False).state.outbox.queued
    monkeypatch.setenv("YEONIEUM_EVENTS_TOPIC_ARN", TOPIC)
    with pytest.raises(RuntimeError):
        create_app(external_sync=False)
    monkeypatch.setenv("YEONIEUM_NOTIFY_QUEUE_URL", "http://example.com/queue")
    with pytest.raises(RuntimeError):
        create_app(external_sync=False)
    monkeypatch.setenv("YEONIEUM_NOTIFY_QUEUE_URL", QUEUE)
    outbox = create_app(external_sync=False).state.outbox
    assert outbox.queued and outbox.workers and outbox.queue_url == QUEUE
