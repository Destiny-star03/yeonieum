"""AI drafting routes: teacher-approved templates (C-26) and owner-only drafts.

Templates are usable only by people who can currently read the source document, and a
draft hides its text again if the owner later loses access to one of its templates.
"""

import json
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.modules.access.policy import unit
from yeonieum.modules.ai_drafts.extract import (
    SUPPORTED,
    Unreadable,
    chunks,
    extract_lines,
    mask_personal,
    outline,
    personal_findings,
)
from yeonieum.modules.ai_drafts.service import build_prompt, to_docx
from yeonieum.modules.documents.policy import can_read

MAX_ACTIVE_DRAFTS = 3
NOT_FOUND = "양식을 찾을 수 없거나 현재 사용할 수 없습니다."


class TemplateIn(BaseModel):
    document_id: str = Field(min_length=1, max_length=100)
    title: str = Field(default="", max_length=100)
    mask_personal: bool = False


class DraftIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=6000)
    instructions: str = Field(default="", max_length=1000)
    template_ids: list[str] = Field(min_length=1, max_length=3)


class ExportIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=100_000)


def install_ai_draft_routes(app, db, actor, now, store, worker, client, disabled_reason=""):
    def require_admin(user):
        if not user["is_admin"]:
            raise HTTPException(403, "AI 양식 학습은 담당 선생님만 승인할 수 있습니다.")

    def source(conn, row):
        return conn.execute("SELECT * FROM documents WHERE id=?", (row["document_id"],)).fetchone()

    def usable(conn, user, row):
        document = source(conn, row)
        return (
            row["removed_at"] is None
            and document is not None
            and document["deleted_at"] is None
            and can_read(conn, user, document, now())
        )

    def template_view(conn, row):
        document = source(conn, row)
        saved = conn.execute(
            "SELECT filename FROM document_versions WHERE document_id=? AND version=?",
            (row["document_id"], row["version"]),
        ).fetchone()
        creator = conn.execute("SELECT name FROM users WHERE id=?", (row["created_by"],)).fetchone()
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM ai_template_chunks WHERE template_id=?", (row["id"],)
        ).fetchone()
        return {
            "id": row["id"],
            "title": row["title"],
            "document_id": row["document_id"],
            "document_title": document["title"],
            "org_name": unit(conn, document["org_id"])["name"],
            "academic_year": document["academic_year"],
            "filename": saved["filename"] if saved else "",
            "version": row["version"],
            "current_version": document["current_version"],
            "outdated": document["current_version"] != row["version"],
            "outline": json.loads(row["outline"]),
            "char_count": row["char_count"],
            "chunk_count": count["n"],
            "created_at": row["created_at"],
            "created_by_name": creator["name"] if creator else "",
        }

    def active_template(conn, user, ident):
        row = conn.execute("SELECT * FROM ai_templates WHERE id=?", (ident,)).fetchone()
        if not row or not usable(conn, user, row):
            raise HTTPException(404, NOT_FOUND)
        return row

    def draft_view(conn, user, row, full=True):
        sources, hidden = [], False
        for ident in json.loads(row["template_ids"]):
            template = conn.execute("SELECT * FROM ai_templates WHERE id=?", (ident,)).fetchone()
            document = source(conn, template) if template else None
            if document is not None and not can_read(conn, user, document, now()):
                hidden = True
                continue
            if template:
                sources.append(
                    {"id": ident, "title": template["title"], "removed": template["removed_at"] is not None}
                )
        ahead = 0
        if row["status"] == "queued":
            ahead = conn.execute(
                "SELECT COUNT(*) AS n FROM ai_drafts WHERE deleted_at IS NULL AND "
                "(status='running' OR (status='queued' AND created_at<?))",
                (row["created_at"],),
            ).fetchone()["n"]
        output = "" if hidden else row["output"]
        view = {
            "id": row["id"],
            "title": row["title"],
            "status": row["status"],
            "error": row["error"],
            "hidden": hidden,
            "sources": sources,
            "model": row["model"],
            "queue_ahead": ahead,
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }
        if full:
            return {**view, "content": row["content"], "instructions": row["instructions"], "output": output}
        return {**view, "preview": output[:80]}

    def own_draft(conn, user, ident):
        row = conn.execute(
            "SELECT * FROM ai_drafts WHERE id=? AND user_id=? AND deleted_at IS NULL", (ident, user["id"])
        ).fetchone()
        if not row:
            raise HTTPException(404, "작성 기록을 찾을 수 없습니다.")
        return row

    @app.get("/api/ai/status")
    async def status(user=Depends(actor)):
        state = (
            await run_in_threadpool(client.status) if client else {"available": False, "model_ready": False}
        )
        return {
            "enabled": client is not None,
            "model": client.model if client else "",
            **state,
            "message": disabled_reason,
            "can_manage_templates": bool(user["is_admin"]),
        }

    @app.get("/api/ai/templates")
    def templates(user=Depends(actor), conn=Depends(db)):
        rows = conn.execute("SELECT * FROM ai_templates WHERE removed_at IS NULL ORDER BY created_at DESC")
        return {"items": [template_view(conn, row) for row in rows.fetchall() if usable(conn, user, row)]}

    @app.get("/api/ai/template-candidates")
    def candidates(user=Depends(actor), conn=Depends(db)):
        require_admin(user)
        registered = {
            row["document_id"]: row["version"]
            for row in conn.execute("SELECT document_id, version FROM ai_templates WHERE removed_at IS NULL")
        }
        items = []
        for document in conn.execute(
            "SELECT d.*, v.filename FROM documents d JOIN document_versions v "
            "ON v.document_id=d.id AND v.version=d.current_version "
            "WHERE d.deleted_at IS NULL ORDER BY d.academic_year DESC, d.updated_at DESC"
        ).fetchall():
            if Path(document["filename"]).suffix.lower() not in SUPPORTED:
                continue
            if not can_read(conn, user, document, now()):
                continue
            items.append(
                {
                    "id": document["id"],
                    "title": document["title"],
                    "org_name": unit(conn, document["org_id"])["name"],
                    "academic_year": document["academic_year"],
                    "category": document["category"],
                    "filename": document["filename"],
                    "registered": document["id"] in registered,
                    "registered_version": registered.get(document["id"]),
                    "current_version": document["current_version"],
                }
            )
            if len(items) == 300:
                break
        return {"items": items}

    @app.post("/api/ai/templates", status_code=201)
    def register(body: TemplateIn, user=Depends(actor), conn=Depends(db)):
        require_admin(user)
        document = conn.execute("SELECT * FROM documents WHERE id=?", (body.document_id,)).fetchone()
        if (
            not document
            or document["deleted_at"]
            or not document["current_version"]
            or not can_read(conn, user, document, now())
        ):
            raise HTTPException(404, "자료가 없거나 현재 접근할 수 없습니다.")
        saved = dict(
            conn.execute(
                "SELECT * FROM document_versions WHERE document_id=? AND version=?",
                (document["id"], document["current_version"]),
            ).fetchone()
        )
        try:
            with store.verified(saved) as path:
                lines = extract_lines(path, saved["filename"])
        except Unreadable as error:
            raise HTTPException(422, str(error)) from error
        found = personal_findings(lines)
        if found and not body.mask_personal:
            raise HTTPException(
                422,
                {
                    "code": "personal_data",
                    "findings": found,
                    "message": f"개인정보로 보이는 내용({', '.join(found)})이 있어 학습하지 않았습니다. "
                    "가리고 학습하거나, 해당 내용을 지운 파일을 새 버전으로 올려 주세요.",
                },
            )
        lines = mask_personal(lines) if found else lines
        parts = chunks(lines)
        ident, at = str(uuid4()), stamp(now())
        with transaction(conn):
            latest = conn.execute(
                "SELECT current_version, deleted_at FROM documents WHERE id=?", (document["id"],)
            ).fetchone()
            if latest["deleted_at"] or latest["current_version"] != saved["version"]:
                raise HTTPException(409, "학습하는 동안 자료가 바뀌었습니다. 다시 시도해 주세요.")
            previous = conn.execute(
                "SELECT id FROM ai_templates WHERE document_id=? AND removed_at IS NULL", (document["id"],)
            ).fetchone()
            if previous:
                conn.execute(
                    "UPDATE ai_templates SET removed_at=?, removed_by=? WHERE id=?",
                    (at, user["id"], previous["id"]),
                )
            conn.execute(
                "INSERT INTO ai_templates (id,document_id,version,title,outline,char_count,created_by,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    ident,
                    document["id"],
                    saved["version"],
                    body.title.strip() or document["title"],
                    json.dumps(outline(lines), ensure_ascii=False),
                    sum(len(text) for _, text in lines),
                    user["id"],
                    at,
                ),
            )
            for seq, (heading, text) in enumerate(parts):
                conn.execute(
                    "INSERT INTO ai_template_chunks VALUES (?,?,?,?)", (ident, seq, heading[:200], text)
                )
            audit(
                conn,
                user,
                document["org_id"],
                "ai_template.register",
                ident,
                {
                    "document_id": document["id"],
                    "version": saved["version"],
                    "replaced": previous["id"] if previous else None,
                    "masked": found,
                },
            )
            row = conn.execute("SELECT * FROM ai_templates WHERE id=?", (ident,)).fetchone()
            return template_view(conn, row)

    @app.post("/api/ai/templates/{ident}/remove")
    def remove(ident: str, user=Depends(actor), conn=Depends(db)):
        require_admin(user)
        with transaction(conn):
            row = active_template(conn, user, ident)
            conn.execute(
                "UPDATE ai_templates SET removed_at=?, removed_by=? WHERE id=?",
                (stamp(now()), user["id"], ident),
            )
            audit(
                conn,
                user,
                source(conn, row)["org_id"],
                "ai_template.remove",
                ident,
                {"document_id": row["document_id"]},
            )
        return {"ok": True}

    @app.get("/api/ai/drafts")
    def drafts(user=Depends(actor), conn=Depends(db)):
        rows = conn.execute(
            "SELECT * FROM ai_drafts WHERE user_id=? AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 20",
            (user["id"],),
        ).fetchall()
        return {"items": [draft_view(conn, user, row, full=False) for row in rows]}

    @app.post("/api/ai/drafts", status_code=201)
    def create_draft(body: DraftIn, user=Depends(actor), conn=Depends(db)):
        if client is None:
            raise HTTPException(503, disabled_reason or "AI 작성을 사용할 수 없습니다.")
        ids = list(dict.fromkeys(body.template_ids))
        chosen = []
        for ident in ids:
            row = active_template(conn, user, ident)
            saved = conn.execute(
                "SELECT filename FROM document_versions WHERE document_id=? AND version=?",
                (row["document_id"], row["version"]),
            ).fetchone()
            chosen.append(
                {
                    "title": row["title"],
                    "filename": saved["filename"] if saved else "",
                    "outline": json.loads(row["outline"]),
                    "chunks": [
                        (part["seq"], part["heading"], part["body"])
                        for part in conn.execute(
                            "SELECT * FROM ai_template_chunks WHERE template_id=? ORDER BY seq", (ident,)
                        )
                    ],
                }
            )
        prompt = build_prompt(chosen, body.title.strip(), body.content.strip(), body.instructions.strip())
        ident = str(uuid4())
        with transaction(conn):
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM ai_drafts WHERE user_id=? AND deleted_at IS NULL "
                "AND status IN ('queued','running')",
                (user["id"],),
            ).fetchone()["n"]
            if active >= MAX_ACTIVE_DRAFTS:
                raise HTTPException(429, "진행 중인 작성이 끝난 뒤 다시 요청해 주세요.")
            conn.execute(
                "INSERT INTO ai_drafts (id,user_id,title,content,instructions,template_ids,prompt,model,status,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,'queued',?)",
                (
                    ident,
                    user["id"],
                    body.title.strip(),
                    body.content.strip(),
                    body.instructions.strip(),
                    json.dumps(ids),
                    json.dumps(prompt, ensure_ascii=False),
                    client.model,
                    stamp(now()),
                ),
            )
        worker.notify()
        return draft_view(conn, user, own_draft(conn, user, ident))

    @app.get("/api/ai/drafts/{ident}")
    def draft(ident: str, user=Depends(actor), conn=Depends(db)):
        return draft_view(conn, user, own_draft(conn, user, ident))

    @app.post("/api/ai/drafts/{ident}/cancel")
    def cancel(ident: str, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            own_draft(conn, user, ident)
            conn.execute(
                "UPDATE ai_drafts SET status='canceled', finished_at=? WHERE id=? AND status IN ('queued','running')",
                (stamp(now()), ident),
            )
        return draft_view(conn, user, own_draft(conn, user, ident))

    @app.post("/api/ai/drafts/{ident}/delete")
    def delete(ident: str, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            own_draft(conn, user, ident)
            at = stamp(now())
            conn.execute(
                "UPDATE ai_drafts SET status=CASE WHEN status IN ('queued','running') THEN 'canceled' ELSE status END, "
                "deleted_at=?, output='', content='', prompt='{}' WHERE id=?",
                (at, ident),
            )
        return {"ok": True}

    @app.post("/api/ai/export")
    def export(body: ExportIn, user=Depends(actor)):
        name = "".join(ch for ch in body.title.strip() if ch not in '\\/:*?"<>|') or "초안"
        return Response(
            to_docx(body.text),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.docx')}"},
        )
