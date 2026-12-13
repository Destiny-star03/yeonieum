"""Local rehearsal and AWS sandbox application entry point."""

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from yeonieum.core.database import connect, initialize, transaction
from yeonieum.core.local import web_port
from yeonieum.core.outbox import Outbox
from yeonieum.core.postgres import configured_postgres
from yeonieum.modules.access.router import install_routes
from yeonieum.modules.budgets.router import install_budget_routes
from yeonieum.modules.calendar.dynamo_cache import DynamoCalendarCache
from yeonieum.modules.calendar.external_calendar import ExternalCalendar, install_external_routes
from yeonieum.modules.calendar.router import install_calendar_routes
from yeonieum.modules.documents.router import install_document_routes
from yeonieum.modules.documents.storage import FileStore
from yeonieum.modules.handovers.router import install_handover_routes
from yeonieum.modules.knowledge.jobs import SummaryQueue
from yeonieum.modules.knowledge.llm import GemmaSummarizer, SchoolLlmSummarizer, Unconfigured
from yeonieum.modules.knowledge.router import install_knowledge_routes
from yeonieum.modules.notifications.router import install_notification_routes
from yeonieum.modules.notifications.service import DOCUMENT_EVENT, handle_document_event
from yeonieum.modules.organizations.seed import seed, seed_sandbox_structure

ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000", "http://127.0.0.1:8000"}


def create_app(
    db_path=None,
    clock=None,
    external_sync=None,
    external_fetcher=None,
    event_clients=None,
    ai_client=None,
    ai_queue_clients=None,
):
    """event_clients=(sns, topic_arn, sqs, queue_url) and ai_queue_clients=(sqs, jobs_url,
    results_url) let tests drive workers by hand; ai_client replaces the local Gemma 4 summarizer."""
    origins = ORIGINS | {f"http://localhost:{web_port()}", f"http://127.0.0.1:{web_port()}"}
    allowed_hosts = ["localhost", "127.0.0.1", "testserver"]
    mode = os.environ.get("YEONIEUM_MODE", "local-demo")
    if mode not in {"local-demo", "sandbox"}:
        raise RuntimeError("Unsupported YEONIEUM_MODE.")
    sandbox = mode == "sandbox"
    postgres = configured_postgres() if db_path is None else None
    s3_client = bucket = calendar_cache = None
    sns = topic_arn = sqs = queue_url = None
    if sandbox:
        public_origin = os.environ.get("YEONIEUM_PUBLIC_ORIGIN", "")
        origin = urlsplit(public_origin)
        if not origin.hostname or public_origin != f"https://{origin.hostname}":
            raise RuntimeError("Set YEONIEUM_PUBLIC_ORIGIN to the public HTTPS origin.")
        origins = {public_origin}
        allowed_hosts = [origin.hostname, "localhost", "127.0.0.1"]
        if postgres is None and db_path is None:
            raise RuntimeError("Configure a separate PostgreSQL database for the sandbox.")
        if db_path is None:
            bucket = os.environ.get("YEONIEUM_S3_BUCKET")
            table = os.environ.get("YEONIEUM_DYNAMODB_TABLE")
            region = os.environ.get("AWS_REGION")
            if not all((bucket, table, region)):
                raise RuntimeError("Configure the sandbox region, S3 bucket and DynamoDB table.")
            session = boto3.session.Session(region_name=region)
            client_options = Config(connect_timeout=3, read_timeout=15, retries={"total_max_attempts": 3})
            s3_client = session.client("s3", config=client_options)
            calendar_cache = DynamoCalendarCache(session.client("dynamodb", config=client_options), table)
            topic_arn = os.environ.get("YEONIEUM_EVENTS_TOPIC_ARN") or None
            queue_url = os.environ.get("YEONIEUM_NOTIFY_QUEUE_URL") or None
            if bool(topic_arn) != bool(queue_url):
                raise RuntimeError(
                    "Set both YEONIEUM_EVENTS_TOPIC_ARN and YEONIEUM_NOTIFY_QUEUE_URL, or neither."
                )
            if topic_arn:
                if not topic_arn.startswith("arn:aws:sns:") or not queue_url.startswith("https://sqs."):
                    raise RuntimeError("Use the SNS topic ARN and the SQS queue URL from the base stack.")
                sns = session.client("sns", config=client_options)
                # Long polling waits 20 seconds, so the read timeout must be longer.
                sqs = session.client(
                    "sqs",
                    config=Config(connect_timeout=3, read_timeout=30, retries={"total_max_attempts": 3}),
                )
    if postgres:
        storage_root = os.environ.get("YEONIEUM_STORAGE_ROOT")
        if not storage_root:
            raise RuntimeError("Set YEONIEUM_STORAGE_ROOT for PostgreSQL file storage.")
        database = postgres
        document_root = Path(storage_root) / "files"
        evidence_root = Path(storage_root) / "evidence"
    else:
        database = Path(
            db_path
            or os.environ.get("YEONIEUM_DB_PATH")
            or Path(__file__).resolve().parents[4] / "local-data" / "prototype.sqlite3"
        )
        database.parent.mkdir(parents=True, exist_ok=True)
        document_root = database.parent / f"{database.stem}-files"
        evidence_root = database.parent / f"{database.stem}-evidence"
    now = clock or (lambda: datetime.now(timezone.utc))
    if event_clients is not None:
        sns, topic_arn, sqs, queue_url = event_clients
    outbox = Outbox(
        database,
        connect,
        transaction,
        now,
        {DOCUMENT_EVENT: handle_document_event},
        sns=sns,
        topic_arn=topic_arn,
        sqs=sqs,
        queue_url=queue_url,
        workers=event_clients is None,
    )
    ai_queue = None
    if ai_queue_clients is not None:
        ai_sqs, jobs_url, results_url = ai_queue_clients
        ai_queue = SummaryQueue(
            database, connect, transaction, now, ai_sqs, jobs_url, results_url, workers=False
        )
    elif os.environ.get("YEONIEUM_AI_JOBS_QUEUE_URL") or os.environ.get("YEONIEUM_AI_RESULTS_QUEUE_URL"):
        jobs_url = os.environ.get("YEONIEUM_AI_JOBS_QUEUE_URL")
        results_url = os.environ.get("YEONIEUM_AI_RESULTS_QUEUE_URL")
        region = os.environ.get("AWS_REGION")
        if not (jobs_url and results_url and region):
            raise RuntimeError(
                "Set AWS_REGION, YEONIEUM_AI_JOBS_QUEUE_URL and YEONIEUM_AI_RESULTS_QUEUE_URL."
            )
        # C-26: summaries go to the team PC worker. Long polling waits 20 seconds.
        ai_sqs = boto3.session.Session(region_name=region).client(
            "sqs", config=Config(connect_timeout=3, read_timeout=30, retries={"total_max_attempts": 3})
        )
        ai_queue = SummaryQueue(database, connect, transaction, now, ai_sqs, jobs_url, results_url)
    if ai_client is not None:
        summarizer, ai_reason = ai_client, ""
    elif os.environ.get("YEONIEUM_AI", "1") == "0":
        summarizer, ai_reason = None, "AI 요약이 꺼져 있습니다(YEONIEUM_AI=0)."
    elif os.environ.get("YEONIEUM_AI_PROVIDER") == "ollama":
        summarizer, ai_reason = GemmaSummarizer(), ""
    else:
        # C-43: the school LLM server. The key file stays out of Git; on AWS the instance
        # writes it from Secrets Manager like the database password.
        key_file = (
            Path("/run/secrets/ai-api-key")
            if sandbox
            else Path(__file__).resolve().parents[4] / "local-data" / "secrets" / "ai-api-key.txt"
        )
        try:
            summarizer, ai_reason = SchoolLlmSummarizer.from_env(key_file), ""
        except Unconfigured as error:
            summarizer, ai_reason = None, str(error)
    external = ExternalCalendar(
        database,
        now,
        enabled=(os.environ.get("YEONIEUM_EXTERNAL_SYNC", "1") != "0" and db_path is None)
        if external_sync is None
        else external_sync,
        fetcher=external_fetcher,
        cache=calendar_cache,
    )

    @asynccontextmanager
    async def lifespan(app):
        conn = connect(database)
        try:
            initialize(conn)
            if sandbox:
                seed_sandbox_structure(conn)
            else:
                seed(conn)
        finally:
            conn.close()
        outbox.prune()
        outbox.start()
        if ai_queue:
            ai_queue.start()
        task = asyncio.create_task(external.run()) if external.enabled else None
        try:
            yield
        finally:
            outbox.stop()
            if ai_queue:
                ai_queue.stop()
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="연이음",
        lifespan=lifespan,
        docs_url=None if sandbox else "/docs",
        redoc_url=None if sandbox else "/redoc",
        openapi_url=None if sandbox else "/openapi.json",
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    app.state.outbox = outbox
    app.state.ai_queue = ai_queue

    if sandbox:

        @app.exception_handler(RequestValidationError)
        async def protect_credentials(request: Request, exc: RequestValidationError):
            if request.url.path in {"/api/auth/login", "/api/auth/signup"}:
                return JSONResponse(
                    {"detail": "아이디, 비밀번호 또는 초대 코드의 입력 형식을 확인해 주세요."},
                    status_code=422,
                )
            return await request_validation_exception_handler(request, exc)

    @app.middleware("http")
    async def boundary(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin") not in origins:
            return Response("허용되지 않은 요청 출처입니다.", status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    db, actor = install_routes(app, database, now, sandbox=sandbox)
    document_store = FileStore(document_root, s3_client, bucket, "documents")
    install_document_routes(app, db, actor, now, document_store, outbox)
    # C-42 everywhere; on AWS the summary itself comes from the team PC worker (C-26).
    install_knowledge_routes(app, db, actor, now, document_store, summarizer, ai_reason, ai_queue)
    install_budget_routes(app, db, actor, now, FileStore(evidence_root, s3_client, bucket, "evidence"))
    install_handover_routes(app, db, actor, now)
    install_calendar_routes(app, db, actor, now)
    install_notification_routes(app, db, actor, now)
    install_external_routes(app, db, actor, now, external)
    return app
