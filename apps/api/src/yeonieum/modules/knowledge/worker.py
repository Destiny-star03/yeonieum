"""Team PC worker for AI 자료 찾기 (C-26). Run it on the PC that has Ollama and Gemma 4:

    $env:PYTHONPATH = 'apps/api/src'
    .\\.venv\\Scripts\\python.exe -m yeonieum.modules.knowledge.worker `
        --jobs-queue <AiJobsQueueUrl> --results-queue <AiResultsQueueUrl>

AWS credentials come from the normal boto3 chain (the lab's temporary credentials in
~/.aws/credentials). The worker only makes outbound calls: SQS over HTTPS and Ollama on
127.0.0.1. Job messages are treated as untrusted data and never as instructions.
"""

import argparse
import json
import logging
import os
import sys
import time

from yeonieum.modules.knowledge.llm import GemmaSummarizer

HEARTBEAT_SECONDS = 30
MAX_QUESTION = 500
MAX_TITLE = 300
MAX_TEXT = 8000
log = logging.getLogger("yeonieum.ai_worker")


def parse_job(body):
    """The summary request inside a job message, or None when it is malformed."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not (
        isinstance(data, dict)
        and data.get("type") == "summarize"
        and isinstance(data.get("job_id"), str)
        and 0 < len(data["job_id"]) <= 64
        and all(isinstance(data.get(key), str) for key in ("question", "title", "text"))
        and len(data["question"]) <= MAX_QUESTION
        and len(data["title"]) <= MAX_TITLE
        and 0 < len(data["text"]) <= MAX_TEXT
    ):
        return None
    return data


def heartbeat(sqs, results_url, summarizer):
    status = summarizer.status()
    sqs.send_message(
        QueueUrl=results_url,
        MessageBody=json.dumps({"type": "heartbeat", "model": summarizer.model, "ready": status["ready"]}),
    )
    return status


def work_once(sqs, jobs_url, results_url, summarizer, wait_seconds=20):
    """Take at most one job, answer it and delete it. Returns the number of jobs handled."""
    response = sqs.receive_message(
        QueueUrl=jobs_url, MaxNumberOfMessages=1, WaitTimeSeconds=wait_seconds, VisibilityTimeout=180
    )
    handled = 0
    for message in response.get("Messages", []):
        job = parse_job(message.get("Body", ""))
        if job is not None:
            summary = summarizer.summarize(job["question"], job["title"], job["text"])
            sqs.send_message(
                QueueUrl=results_url,
                MessageBody=json.dumps(
                    {
                        "type": "result",
                        "job_id": job["job_id"],
                        "ok": summary is not None,
                        "summary": summary,
                    },
                    ensure_ascii=False,
                ),
            )
            handled += 1
        else:
            log.warning("Dropping a malformed job message.")
        sqs.delete_message(QueueUrl=jobs_url, ReceiptHandle=message["ReceiptHandle"])
    return handled


def run(
    sqs,
    jobs_url,
    results_url,
    summarizer,
    should_stop=lambda: False,
    clock=time.monotonic,
    pause=time.sleep,
):
    last = None
    while not should_stop():
        try:
            if last is None or clock() - last >= HEARTBEAT_SECONDS:
                status = heartbeat(sqs, results_url, summarizer)
                if not status["ready"]:
                    log.warning("Ollama or %s is not ready on this PC.", summarizer.model)
                last = clock()
            # Wait less than a heartbeat interval so the next heartbeat is on time.
            if work_once(sqs, jobs_url, results_url, summarizer, wait_seconds=10):
                log.info("Returned one summary.")
        except Exception as exc:
            # Lab credentials expire with the session: keep running and retry after a pause.
            log.warning("SQS call failed (%s). Check the lab credentials; retrying.", type(exc).__name__)
            pause(10)


def main(argv=None):
    parser = argparse.ArgumentParser(description="연이음 AI 자료 찾기 PC 작업기 (Gemma 4 / Ollama)")
    parser.add_argument("--jobs-queue", default=os.environ.get("YEONIEUM_AI_JOBS_QUEUE_URL"))
    parser.add_argument("--results-queue", default=os.environ.get("YEONIEUM_AI_RESULTS_QUEUE_URL"))
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    args = parser.parse_args(argv)
    if not (args.jobs_queue and args.results_queue):
        parser.error("--jobs-queue and --results-queue (base stack outputs) are required.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    import boto3
    from botocore.config import Config

    sqs = boto3.session.Session(region_name=args.region).client(
        "sqs", config=Config(connect_timeout=3, read_timeout=30, retries={"total_max_attempts": 3})
    )
    summarizer = GemmaSummarizer()
    log.info("Waiting for summary jobs with %s. Press Ctrl+C to stop.", summarizer.model)
    try:
        run(sqs, args.jobs_queue, args.results_queue, summarizer)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
