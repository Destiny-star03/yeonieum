"""Transactional outbox for follow-up work such as portal notifications.

A business change records an event row in the same transaction. Without a queue
(local rehearsal) the event is handled immediately inside that transaction, so the
result is the same as calling the handler directly. In the AWS sandbox a publisher
thread sends each committed event to the SNS topic, SNS fans it out to the notify
SQS queue, and a consumer thread on every API instance handles it.

Messages carry only the event id and kind. The payload stays in the database, so
document titles or previous sharing settings never leave RDS. Handlers must be
idempotent: SQS may deliver the same message twice and a publish that succeeds just
before a crash is sent again.
"""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from yeonieum.core.postgres import PostgresConnection

SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox_events (
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
 published_at TEXT, processed_at TEXT
);
CREATE INDEX IF NOT EXISTS outbox_unpublished ON outbox_events(created_at) WHERE published_at IS NULL;
"""
RETENTION = timedelta(days=7)
log = logging.getLogger("yeonieum.outbox")


def _stamp(moment):
    return moment.astimezone(timezone.utc).isoformat()


class Outbox:
    def __init__(
        self,
        database,
        connect,
        transaction,
        now,
        handlers,
        *,
        sns=None,
        topic_arn=None,
        sqs=None,
        queue_url=None,
        workers=True,
    ):
        if bool(sns and topic_arn) != bool(sqs and queue_url):
            raise RuntimeError("Configure both the events topic and the notify queue, or neither.")
        self.database, self.connect, self.transaction, self.now = database, connect, transaction, now
        self.handlers = handlers
        self.sns, self.topic_arn, self.sqs, self.queue_url = sns, topic_arn, sqs, queue_url
        self.workers = workers
        self._stop = threading.Event()
        self._threads = []

    @property
    def queued(self):
        return self.sns is not None

    # ---- write side (inside the caller's transaction) ----
    def record(self, conn, kind, payload, at):
        if kind not in self.handlers:
            raise ValueError(f"No handler for outbox event {kind}.")
        ident = str(uuid4())
        conn.execute(
            "INSERT INTO outbox_events(id,kind,payload,created_at) VALUES (?,?,?,?)",
            (ident, kind, json.dumps(payload, ensure_ascii=False), _stamp(at)),
        )
        if not self.queued:
            self.process(conn, ident)
        return ident

    def process(self, conn, ident):
        """Handle one event once. Returns False when it is unknown or already handled."""
        row = conn.execute("SELECT * FROM outbox_events WHERE id=?", (ident,)).fetchone()
        if row is None or row["processed_at"] is not None:
            return False
        # Handlers judge the event as of the moment it was recorded.
        self.handlers[row["kind"]](
            conn, json.loads(row["payload"]), datetime.fromisoformat(row["created_at"])
        )
        at = _stamp(self.now())
        conn.execute(
            "UPDATE outbox_events SET processed_at=?,published_at=coalesce(published_at,?) WHERE id=?",
            (at, at, ident),
        )
        return True

    # ---- publisher ----
    def publish_pending(self, limit=10):
        """Send committed, unpublished events to SNS. Returns the number sent."""
        conn = self.connect(self.database)
        try:
            postgres = isinstance(conn, PostgresConnection)
            scope = conn.transaction() if postgres else self.transaction(conn)
            with scope:
                rows = conn.execute(
                    "SELECT id,kind FROM outbox_events WHERE published_at IS NULL ORDER BY created_at,id LIMIT ?"
                    + (" FOR UPDATE SKIP LOCKED" if postgres else ""),
                    (limit,),
                ).fetchall()
                for row in rows:
                    self.sns.publish(
                        TopicArn=self.topic_arn,
                        Message=json.dumps({"event_id": row["id"], "kind": row["kind"]}),
                        MessageAttributes={"kind": {"DataType": "String", "StringValue": row["kind"]}},
                    )
                    conn.execute(
                        "UPDATE outbox_events SET published_at=? WHERE id=?", (_stamp(self.now()), row["id"])
                    )
            return len(rows)
        finally:
            conn.close()

    # ---- consumer ----
    def consume_once(self, wait_seconds=20):
        """Receive one batch from the notify queue. Returns the number of messages deleted."""
        response = self.sqs.receive_message(
            QueueUrl=self.queue_url, MaxNumberOfMessages=10, WaitTimeSeconds=wait_seconds
        )
        deleted = 0
        for message in response.get("Messages", []):
            ident = _event_id(message.get("Body", ""))
            if ident is None:
                # Leave it on the queue; after five receives SQS moves it to the dead-letter queue.
                log.warning("Ignoring an outbox message without an event id.")
                continue
            try:
                conn = self.connect(self.database)
                try:
                    with self.transaction(conn):
                        self.process(conn, ident)
                finally:
                    conn.close()
            except Exception as exc:
                log.warning("Outbox event %s failed: %s", ident, type(exc).__name__)
                continue
            self.sqs.delete_message(QueueUrl=self.queue_url, ReceiptHandle=message["ReceiptHandle"])
            deleted += 1
        return deleted

    def prune(self):
        cutoff = _stamp(self.now() - RETENTION)
        conn = self.connect(self.database)
        try:
            with self.transaction(conn):
                conn.execute(
                    "DELETE FROM outbox_events WHERE processed_at IS NOT NULL AND processed_at<?", (cutoff,)
                )
        finally:
            conn.close()

    # ---- background threads ----
    def start(self):
        if not (self.queued and self.workers) or self._threads:
            return
        self._stop.clear()
        for name, target in (
            ("outbox-publisher", self._publish_loop),
            ("outbox-consumer", self._consume_loop),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self):
        self._stop.set()
        self._threads = []

    def _publish_loop(self):
        pruned = datetime.min.replace(tzinfo=timezone.utc)
        while not self._stop.is_set():
            delay = 1.0
            try:
                if self.publish_pending():
                    delay = 0.0
                if self.now() - pruned > timedelta(hours=1):
                    self.prune()
                    pruned = self.now()
            except Exception as exc:
                log.warning("Outbox publish failed: %s", type(exc).__name__)
                delay = 5.0
            self._stop.wait(delay)

    def _consume_loop(self):
        while not self._stop.is_set():
            try:
                self.consume_once()
            except Exception as exc:
                log.warning("Outbox receive failed: %s", type(exc).__name__)
                self._stop.wait(5.0)


def _event_id(body):
    try:
        data = json.loads(body)
        if isinstance(data, dict) and data.get("Type") == "Notification":
            # Subscriptions without raw delivery wrap the message in an SNS envelope.
            data = json.loads(data["Message"])
        ident = data["event_id"]
    except (ValueError, KeyError, TypeError):
        return None
    return ident if isinstance(ident, str) and len(ident) <= 64 else None
