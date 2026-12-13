"""AI 자료 찾기 through the team PC worker (C-26): API → ai-jobs SQS → worker → ai-results SQS."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from test_documents import ORIGIN, metadata, sign_in, upload
from test_knowledge import GUIDE

from yeonieum.main import create_app
from yeonieum.modules.knowledge import worker

JOBS = "https://sqs.us-east-1.amazonaws.com/000000000000/ai-jobs"
RESULTS = "https://sqs.us-east-1.amazonaws.com/000000000000/ai-results"


class FakeSqs:
    """Two queues addressed by URL; enough of SQS for both the API and the worker."""

    def __init__(self):
        self.queues = {JOBS: [], RESULTS: []}
        self.deleted, self.count, self.fail_send = [], 0, False

    def send_message(self, QueueUrl, MessageBody):
        if self.fail_send:
            raise ConnectionError("synthetic network failure")
        self.count += 1
        self.queues[QueueUrl].append({"ReceiptHandle": f"r{self.count}", "Body": MessageBody})

    def receive_message(self, QueueUrl, MaxNumberOfMessages, WaitTimeSeconds, VisibilityTimeout=None):
        batch = self.queues[QueueUrl][:MaxNumberOfMessages]
        self.queues[QueueUrl] = self.queues[QueueUrl][MaxNumberOfMessages:]
        return {"Messages": batch}

    def delete_message(self, QueueUrl, ReceiptHandle):
        self.deleted.append(ReceiptHandle)


class FakeGemma:
    model = "gemma4:e4b"

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def status(self):
        return {"available": True, "ready": True, "model": self.model}

    def summarize(self, question, title, text):
        self.calls.append((question, title, text))
        return self.reply


SUMMARY = {
    "overview": "가을 축제 부스 신청 방법을 안내합니다. 담당 010-1234-5678",
    "points": ["개막 5일 전까지 신청서 제출", "전기 사용 시 콘센트 수 기재"],
    "answer": "개막 5일 전까지 학생회실에 제출합니다.",
}


@pytest.fixture
def queued(tmp_path):
    sqs, clock = FakeSqs(), [datetime(2026, 6, 1, tzinfo=timezone.utc)]
    app = create_app(tmp_path / "ai.sqlite3", lambda: clock[0], ai_queue_clients=(sqs, JOBS, RESULTS))
    with TestClient(app, headers=ORIGIN) as client:
        sign_in(client)
        guide = upload(client, GUIDE.encode(), metadata=metadata(title="가을 축제 부스 안내"))
        yield client, app.state.ai_queue, sqs, clock, guide


def summarize(client, document_id, question="부스 신청은 언제까지 하나요?"):
    response = client.post("/api/knowledge/summary", json={"document_id": document_id, "question": question})
    assert response.status_code == 200, response.text
    return response.json()


def result(client, job):
    response = client.get(f"/api/knowledge/summary/{job}")
    assert response.status_code == 200, response.text
    return response.json()


def connect_worker(queue, sqs, model):
    worker.heartbeat(sqs, RESULTS, model)
    assert queue.consume_once(wait_seconds=0) == 1


def test_pc_worker_summary_round_trip_is_masked_and_owner_only(queued):
    client, queue, sqs, clock, guide = queued
    model = FakeGemma(SUMMARY)

    # Without a heartbeat the worker is offline: extracted sentences, and nothing is queued.
    assert client.get("/api/knowledge/status").json() == {
        "enabled": True,
        "mode": "worker",
        "available": False,
        "ready": False,
        "model": None,
    }
    assert summarize(client, guide)["method"] == "extract"
    assert sqs.queues[JOBS] == []

    connect_worker(queue, sqs, model)
    assert client.get("/api/knowledge/status").json()["available"] is True
    queued_reply = summarize(client, guide)
    assert queued_reply["method"] == "queued"
    job = queued_reply["job_id"]
    [message] = sqs.queues[JOBS]
    body = json.loads(message["Body"])
    assert body["type"] == "summarize" and body["job_id"] == job
    # Only masked text leaves the database: the contact number never reaches SQS or the PC.
    assert "[연락처]" in body["text"] and "010-1234-5678" not in message["Body"]
    assert result(client, job)["method"] == "queued"

    assert worker.work_once(sqs, JOBS, RESULTS, model, wait_seconds=0) == 1
    assert sqs.queues[JOBS] == [] and model.calls[0][1] == "가을 축제 부스 안내"
    assert queue.consume_once(wait_seconds=0) == 1
    done = result(client, job)
    assert done["method"] == "model"
    assert done["overview"] == "가을 축제 부스 신청 방법을 안내합니다. 담당 [연락처]"
    assert done["answer"] == "개막 5일 전까지 학생회실에 제출합니다."

    # Another account cannot read the job, and the asker loses it with their access.
    sign_in(client, "student-other")
    assert client.get(f"/api/knowledge/summary/{job}").status_code == 404
    sign_in(client)
    assert client.post(f"/api/documents/{guide}/trash", json={"expected_revision": 1}).status_code == 200
    assert client.get(f"/api/knowledge/summary/{job}").status_code == 404


def test_slow_failed_or_unsendable_jobs_fall_back_to_extracted_sentences(queued):
    client, queue, sqs, clock, guide = queued
    connect_worker(queue, sqs, FakeGemma(None))

    slow = summarize(client, guide)["job_id"]
    clock[0] += timedelta(seconds=59)
    assert result(client, slow)["method"] == "queued"
    clock[0] += timedelta(seconds=2)
    assert result(client, slow)["method"] == "extract"

    # The model failing on the PC returns an explicit failure, so the fallback is immediate.
    connect_worker(queue, sqs, FakeGemma(None))
    sqs.queues[JOBS] = []
    failed = summarize(client, guide)["job_id"]
    worker.work_once(sqs, JOBS, RESULTS, FakeGemma(None), wait_seconds=0)
    queue.consume_once(wait_seconds=0)
    assert result(client, failed)["method"] == "extract"

    sqs.fail_send = True
    assert summarize(client, guide)["method"] == "extract"

    # A heartbeat older than 90 seconds means the PC is gone: no new jobs are queued.
    sqs.fail_send = False
    clock[0] += timedelta(seconds=91)
    sqs.queues[JOBS] = []
    assert summarize(client, guide)["method"] == "extract" and sqs.queues[JOBS] == []


def test_results_queue_rejects_forged_or_repeated_messages(queued):
    client, queue, sqs, clock, guide = queued
    connect_worker(queue, sqs, FakeGemma(SUMMARY))
    job = summarize(client, guide)["job_id"]
    for body in (
        "not json",
        json.dumps(["result"]),
        json.dumps({"type": "result", "job_id": job, "ok": True, "summary": {"overview": 3}}),
    ):
        sqs.send_message(RESULTS, body)
    # Malformed messages are removed; the invalid summary marks the job failed, not done.
    assert queue.consume_once(wait_seconds=0) == 3 and sqs.queues[RESULTS] == []
    assert result(client, job)["method"] == "extract"

    job = summarize(client, guide)["job_id"]
    good = {"type": "result", "job_id": job, "ok": True, "summary": SUMMARY}
    sqs.send_message(RESULTS, json.dumps(good))
    sqs.send_message(RESULTS, json.dumps(good | {"summary": SUMMARY | {"answer": "다른 답"}}))
    queue.consume_once(wait_seconds=0)
    # SQS may repeat a message; only the first result counts.
    assert result(client, job)["answer"] == SUMMARY["answer"]


def test_worker_ignores_malformed_jobs_and_survives_expired_credentials():
    sqs, model = FakeSqs(), FakeGemma(SUMMARY)
    for body in ("{}", json.dumps({"type": "summarize", "job_id": "a", "question": "q", "title": "t"})):
        sqs.send_message(JOBS, body)
    assert worker.work_once(sqs, JOBS, RESULTS, model, wait_seconds=0) == 0
    assert worker.work_once(sqs, JOBS, RESULTS, model, wait_seconds=0) == 0
    assert model.calls == [] and sqs.queues[RESULTS] == [] and len(sqs.deleted) == 2

    calls, pauses = [], []

    class Expired(FakeSqs):
        def send_message(self, QueueUrl, MessageBody):
            calls.append(QueueUrl)
            raise RuntimeError("ExpiredToken")

    stop = iter([False, False, True])
    worker.run(Expired(), JOBS, RESULTS, model, should_stop=lambda: next(stop), pause=pauses.append)
    assert calls == [RESULTS, RESULTS] and pauses == [10, 10]
