"""Local question and source approval routes. Library access is checked on every use."""

from datetime import date, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from pydantic import Field

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.modules.access.schemas import StrictModel
from yeonieum.modules.documents.policy import can_read, manager
from yeonieum.modules.knowledge.answer import (
    DEMO_EXCERPTS,
    PII,
    SENSITIVE_LABEL,
    Excerpt,
    candidates,
    normalize,
)

MAX_SOURCE_SIZE = 64 * 1024
KST = timezone(timedelta(hours=9))
SOURCE_ROWS = """SELECT d.*, v.filename, v.storage_key, v.size, v.checksum,
                        k.approval_id, k.excerpt, k.valid_until, k.revoked_at,
                        k.version AS approved_version, k.revision AS approved_revision
                 FROM documents d JOIN document_versions v
                   ON v.document_id=d.id AND v.version=d.current_version
                 LEFT JOIN knowledge_approvals k ON k.document_id=d.id
                 WHERE d.deleted_at IS NULL AND d.audience<>'private'"""


class Question(StrictModel):
    question: str = Field(min_length=2, max_length=500)
    sample: bool = Field(default=False, strict=True)


class Approval(StrictModel):
    expected_revision: int = Field(ge=1, strict=True)
    excerpt: str = Field(min_length=12, max_length=1200)
    valid_until: date
    confirmed: bool = Field(strict=True)


class Revocation(StrictModel):
    approval_id: str = Field(min_length=1, max_length=36)


def eligible(row):
    label = normalize(f"{row['title']} {row['category']} {row['filename']}")
    return (
        Path(row["filename"]).suffix.lower() == ".txt"
        and row["size"] <= MAX_SOURCE_SIZE
        and not (PII.search(label) or SENSITIVE_LABEL.search(label))
    )


def approval_status(row, now):
    if not row["approval_id"]:
        return "unapproved"
    if row["revoked_at"]:
        return "revoked"
    if row["approved_version"] != row["current_version"] or row["approved_revision"] != row["revision"]:
        return "stale"
    if row["valid_until"] < now.astimezone(KST).date().isoformat():
        return "expired"
    return "approved"


def excerpt_from(row):
    return Excerpt(
        row["id"],
        row["approval_id"],
        row["title"],
        row["current_version"],
        row["excerpt"],
        row["valid_until"],
    )


def approver(conn, user, row, current):
    """C-26: only the teacher in charge approves AI knowledge, within their library staff scope."""
    return bool(user["is_admin"]) and can_read(conn, user, row, current) and manager(conn, user, row, current)


def install_knowledge_routes(app, db, actor, now, store, *, selector=None, include_demo=False):

    def manageable_source(conn, user, document_id, current):
        source = conn.execute(SOURCE_ROWS + " AND d.id=?", (document_id,)).fetchone()
        if not source or not eligible(source) or not approver(conn, user, source, current):
            raise HTTPException(404, "이 자료에 대한 AI 승인 권한이 없거나 지원하는 자료를 찾을 수 없습니다.")
        return source

    @app.get("/api/knowledge/sources")
    def sources(user=Depends(actor), conn=Depends(db)):
        current = now()
        return {
            "demo": include_demo,
            "items": [
                {
                    "document_id": row["id"],
                    "title": row["title"],
                    "version": row["current_version"],
                    "revision": row["revision"],
                    "status": approval_status(row, current),
                    "valid_until": row["valid_until"],
                    "approval_id": row["approval_id"] if not row["revoked_at"] else None,
                }
                for row in conn.execute(SOURCE_ROWS + " ORDER BY d.updated_at DESC,d.id")
                if eligible(row) and approver(conn, user, row, current)
            ],
        }

    @app.post("/api/knowledge/sources/{document_id}/approve")
    def approve(document_id: str, data: Approval, request: Request, user=Depends(actor), conn=Depends(db)):
        current = now()
        source = manageable_source(conn, user, document_id, current)
        excerpt = normalize(data.excerpt)
        if not data.confirmed or len(excerpt) < 12 or PII.search(excerpt) or SENSITIVE_LABEL.search(excerpt):
            raise HTTPException(422, "개인정보·민감 내용이 없는 12자 이상의 발췌문을 확인해 주세요.")
        if data.valid_until < current.astimezone(KST).date():
            raise HTTPException(422, "유효 종료일을 오늘 이후로 선택해 주세요.")
        if source["revision"] != data.expected_revision:
            raise HTTPException(409, "자료가 바뀌었습니다. 새 버전을 확인해 주세요.")
        try:
            with store.verified(source) as file, file.open(encoding="utf-8-sig") as text_file:
                content = text_file.read(MAX_SOURCE_SIZE + 1)
        except (OSError, UnicodeError) as exc:
            raise HTTPException(422, "UTF-8 텍스트 원본을 읽을 수 없습니다.") from exc
        if len(content) > MAX_SOURCE_SIZE or excerpt not in normalize(content):
            raise HTTPException(422, "현재 원본에서 그대로 복사한 문장이나 문단을 붙여넣어 주세요.")
        with transaction(conn):
            current = now()
            user = actor(request, conn)
            source = manageable_source(conn, user, document_id, current)
            if (
                source["revision"] != data.expected_revision
                or data.valid_until < current.astimezone(KST).date()
            ):
                raise HTTPException(409, "자료나 유효기간이 바뀌었습니다. 다시 확인해 주세요.")
            conn.execute(
                """INSERT INTO knowledge_approvals
                     (document_id,approval_id,version,revision,excerpt,valid_until,approved_by,approved_at)
                   VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(document_id) DO UPDATE SET
                     approval_id=excluded.approval_id, version=excluded.version, revision=excluded.revision,
                     excerpt=excluded.excerpt, valid_until=excluded.valid_until, approved_by=excluded.approved_by,
                     approved_at=excluded.approved_at, revoked_at=NULL""",
                (
                    document_id,
                    str(uuid4()),
                    source["current_version"],
                    source["revision"],
                    excerpt,
                    data.valid_until.isoformat(),
                    user["id"],
                    stamp(current),
                ),
            )
            audit(
                conn,
                user,
                source["org_id"],
                "knowledge.approve",
                document_id,
                {"version": source["current_version"], "valid_until": data.valid_until.isoformat()},
            )
        return {"status": "approved"}

    @app.post("/api/knowledge/sources/{document_id}/revoke", dependencies=[Depends(actor)])
    def revoke(document_id: str, data: Revocation, request: Request, conn=Depends(db)):
        with transaction(conn):
            current = now()
            user = actor(request, conn)
            source = manageable_source(conn, user, document_id, current)
            if source["approval_id"] != data.approval_id or source["revoked_at"]:
                raise HTTPException(409, "승인 상태가 바뀌었습니다. 새로고침하고 다시 시도해 주세요.")
            conn.execute(
                "UPDATE knowledge_approvals SET revoked_at=? WHERE approval_id=?",
                (stamp(current), data.approval_id),
            )
            audit(
                conn,
                user,
                source["org_id"],
                "knowledge.revoke",
                document_id,
                {"version": source["approved_version"]},
            )
        return {"status": "revoked"}

    @app.post("/api/knowledge/ask")
    def ask(data: Question, request: Request, user=Depends(actor), conn=Depends(db)):
        question = normalize(data.question)
        if len(question) < 2 or PII.search(question):
            raise HTTPException(422, "개인정보를 빼고 질문을 두 글자 이상 입력해 주세요.")
        if data.sample:
            excerpts = DEMO_EXCERPTS if include_demo else ()
        else:
            current = now()
            excerpts = [
                excerpt_from(row)
                for row in conn.execute(SOURCE_ROWS + " AND k.approval_id IS NOT NULL ORDER BY d.id")
                if eligible(row)
                and approval_status(row, current) == "approved"
                and can_read(conn, user, row, current)
            ]
        choices = candidates(question, excerpts)
        if not choices:
            return {"status": "unanswered", "method": "search", "source": None}

        choice = selector.pick(question, choices) if selector else 1
        method = "search" if not selector else "fallback" if choice is None else "model"
        if choice == 0:
            return {"status": "unanswered", "method": method, "source": None}
        selected = choices[(choice or 1) - 1]
        # The model can take time. Recheck the active session, approval and sharing before returning text.
        user = actor(request, conn)
        if selected.document_id:
            row = conn.execute(SOURCE_ROWS + " AND d.id=?", (selected.document_id,)).fetchone()
            current = now()
            if (
                not row
                or row["approval_id"] != selected.approval_id
                or not (
                    eligible(row)
                    and approval_status(row, current) == "approved"
                    and can_read(conn, user, row, current)
                )
            ):
                return {"status": "unanswered", "method": method, "source": None}
        return {"status": "answered", "method": method, "source": selected.citation()}
