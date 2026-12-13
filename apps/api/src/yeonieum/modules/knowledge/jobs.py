"""Summary jobs for the team PC's Gemma 4 (C-26). AWS has no GPU and Bedrock is refused in the
lab, so the API puts a summary job on the ai-jobs SQS queue, the PC worker long-polls it, asks its
local Ollama and answers on the ai-results queue. The PC opens no inbound port.

A job message carries the question, the title and at most a few thousand characters of the file's
text with contact details already masked. Results and worker heartbeats are written to the shared
database by whichever API instance receives them, and every result is checked and masked again
before anyone sees it.
"""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone

log = logging.getLogger("yeonieum.ai_jobs")
WORKER_ID = "pc"
# A worker heartbeats every 30 seconds; after 90 silent seconds it counts as offline.
WORKER_STALE = timedelta(seconds=90)
# A summary the worker has not returned within a minute falls back to extracted sentences.
JOB_TIMEOUT = timedelta(seconds=60)
JOB_RETENTION = timedelta(hours=1)


def _stamp(moment):
    return moment.astimezone(timezone.utc).isoformat()


def _text(value, limit):
    return isinstance(value, str) and len(value) <= limit


def valid_summary(value):
    return (
        isinstance(value, dict)
        and _text(value.get("overview"), 2000)
        and value["overview"].strip() != ""
        and _text(value.get("answer"), 2000)
        and isinstance(value.get("points"), list)
        and len(value["points"]) <= 10
        and all(_text(point, 1000) for point in value["points"])
    )


class SummaryQueue:
    def __init__(self, database, connect, transaction, now, sqs, jobs_url, results_url, *, workers=True):
        if not (jobs_url.startswith("https://sqs.") and results_url.startswith("https://sqs.")):
            raise RuntimeError("Use the ai-jobs and ai-results SQS queue URLs from the base stack.")
        self.database, self.connect, self.transaction, self.now = database, connect, transaction, now
        self.sqs, self.jobs_url, self.results_url = sqs, jobs_url, results_url
        self.workers = workers
        self._stop = threading.Event()
        self._thread = None

    # ---- read side ----
    def status(self, conn):
        row = conn.execute("SELECT * FROM ai_worker_status WHERE id=?", (WORKER_ID,)).fetchone()
        if not row or self.now() - datetime.fromisoformat(row["seen_at"]) > WORKER_STALE:
            return {"available": False, "ready": False, "model": row["model"] if row else None}
        return {"available": True, "ready": bool(row["ready"]), "model": row["model"]}

    # ---- write side ----
    def submit(self, job_id, question, title, text):
        self.sqs.send_message(
            QueueUrl=self.jobs_url,
            MessageBody=json.dumps(
                {"type": "summarize", "job_id": job_id, "question": question, "title": title, "text": text},
                ensure_ascii=False,
            ),
        )

    def prune(self, conn):
        conn.execute("DELETE FROM ai_jobs WHERE created_at<?", (_stamp(self.now() - JOB_RETENTION),))

    # ---- results consumer ----
    def handle(self, conn, body):
        """Apply one result or heartbeat. Returns False for a message that is not one."""
        try:
            data = json.loads(body)
        except ValueError:
            return False
        if not isinstance(data, dict):
            return False
        at = _stamp(self.now())
        if data.get("type") == "heartbeat" and _text(data.get("model"), 100) and data["model"]:
            conn.execute(
                """INSERT INTO ai_worker_status(id,model,ready,seen_at) VALUES (?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET model=excluded.model, ready=excluded.ready,
                   seen_at=excluded.seen_at""",
                (WORKER_ID, data["model"], 1 if data.get("ready") is True else 0, at),
            )
            return True
        if data.get("type") == "result" and _text(data.get("job_id"), 64):
            ok = data.get("ok") is True and valid_summary(data.get("summary"))
            # Only a waiting job takes a result: a duplicate delivery changes nothing.
            conn.execute(
                "UPDATE ai_jobs SET status=?,result=?,finished_at=? WHERE id=? AND status='queued'",
                (
                    "done" if ok else "failed",
                    json.dumps(data["summary"], ensure_ascii=False) if ok else None,
                    at,
                    data["job_id"],
                ),
            )
            return True
        return False

    def consume_once(self, wait_seconds=20):
        response = self.sqs.receive_message(
            QueueUrl=self.results_url, MaxNumberOfMessages=10, WaitTimeSeconds=wait_seconds
        )
        deleted = 0
        for message in response.get("Messages", []):
            try:
                conn = self.connect(self.database)
                try:
                    with self.transaction(conn):
                        known = self.handle(conn, message.get("Body", ""))
                finally:
                    conn.close()
            except Exception as exc:
                log.warning("AI result failed: %s", type(exc).__name__)
                continue
            if not known:
                log.warning("Dropping a message that is not an AI result or heartbeat.")
            # Malformed messages are dropped too: retrying them can never succeed.
            self.sqs.delete_message(QueueUrl=self.results_url, ReceiptHandle=message["ReceiptHandle"])
            deleted += 1
        return deleted

    def start(self):
        if not self.workers or self._thread:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="ai-results", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread = None

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.consume_once()
            except Exception as exc:
                log.warning("AI result receive failed: %s", type(exc).__name__)
                self._stop.wait(5.0)
