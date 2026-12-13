"""AI 자료 찾기 routes. Every search and summary runs under the asker's current library access;
questions, results and summaries are never stored."""

from collections import OrderedDict
from pathlib import Path
from threading import Lock

from fastapi import Depends, HTTPException, Request
from pydantic import Field

from yeonieum.modules.access.schemas import StrictModel
from yeonieum.modules.documents.policy import can_read
from yeonieum.modules.knowledge.extract import SUPPORTED, Unreadable, chunks, extract_lines, mask_personal
from yeonieum.modules.knowledge.search import (
    PII,
    clip,
    extract_summary,
    matching_lines,
    normalize,
    score,
    sensitive,
    terms,
)

ROWS = """SELECT d.*, v.filename, v.storage_key, v.size, v.checksum,
                 o.name AS org_name, f.name AS folder_name
          FROM documents d JOIN document_versions v
            ON v.document_id=d.id AND v.version=d.current_version
          JOIN units o ON o.id=d.org_id
          LEFT JOIN document_folders f ON f.id=d.folder_id
          WHERE d.deleted_at IS NULL AND d.purged_at IS NULL"""
MAX_RESULTS = 5
MODEL_INPUT = 7000
CACHE_SIZE = 256


class Question(StrictModel):
    question: str = Field(min_length=2, max_length=500)


class SummaryRequest(StrictModel):
    document_id: str = Field(min_length=1, max_length=64)
    question: str = Field(default="", max_length=500)


def clean_question(text):
    question = normalize(text)
    if PII.search(question):
        raise HTTPException(422, "전화번호·학번·이메일 같은 개인정보는 빼고 질문해 주세요.")
    return question


class FileText:
    """Masked text per stored file, keyed by its checksum so a new version is read again."""

    def __init__(self, store):
        self.store = store
        self.cache = OrderedDict()
        self.lock = Lock()

    def lines(self, row):
        if Path(row["filename"]).suffix.lower() not in SUPPORTED:
            return None
        key = (row["storage_key"], row["checksum"])
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
        try:
            with self.store.verified(row) as path:
                lines = mask_personal(extract_lines(path, row["filename"]))
        except (Unreadable, HTTPException, OSError):
            lines = None
        with self.lock:
            self.cache[key] = lines
            while len(self.cache) > CACHE_SIZE:
                self.cache.popitem(last=False)
        return lines


def model_text(lines, keywords):
    """The opening of the file plus the sections that mention the question, in document order."""
    parts = chunks(lines)
    ranked = sorted(
        range(len(parts)),
        key=lambda i: (i != 0, -sum(1 for t in keywords if t in parts[i][1].casefold()), i),
    )
    chosen, size = [], 0
    for index in ranked:
        if size + len(parts[index][1]) > MODEL_INPUT and chosen:
            continue
        chosen.append(index)
        size += len(parts[index][1])
    return "\n\n".join(parts[i][1] for i in sorted(chosen))[:MODEL_INPUT]


def masked(summary):
    """Model output is masked again: it may quote contact details the file itself contained."""

    def mask(text):
        return normalize(mask_personal([("para", text)])[0][1])

    points = [clip(point, 240) for point in map(mask, summary["points"]) if point]
    return {
        "overview": clip(mask(summary["overview"]), 400),
        "points": points[:5],
        "answer": clip(mask(summary["answer"]), 300),
    }


def install_knowledge_routes(app, db, actor, now, store, summarizer=None, disabled_reason=""):
    texts = FileText(store)

    def result(row, lines, keywords):
        excluded = sensitive(row)
        return {
            "document_id": row["id"],
            "title": row["title"],
            "org_name": row["org_name"],
            "folder": row["folder_name"],
            "academic_year": row["academic_year"],
            "audience": row["audience"],
            "version": row["current_version"],
            "filename": row["filename"],
            "updated_at": row["updated_at"],
            "summary": "excluded" if excluded else "available" if lines else "unreadable",
            "snippets": [] if excluded or not lines else matching_lines(lines, keywords, 2),
        }

    @app.get("/api/knowledge/status", dependencies=[Depends(actor)])
    def status():
        if summarizer is None:
            return {"enabled": False, "reason": disabled_reason}
        return {"enabled": True, "mode": getattr(summarizer, "mode", "local"), **summarizer.status()}

    @app.post("/api/knowledge/ask")
    def ask(data: Question, user=Depends(actor), conn=Depends(db)):
        keywords = terms(clean_question(data.question))
        if not keywords:
            return {"status": "unclear", "terms": [], "total": 0, "results": []}
        current = now()
        ranked = []
        for row in conn.execute(ROWS + " ORDER BY d.updated_at DESC,d.id"):
            if not can_read(conn, user, row, current):
                continue
            # Excluded files are still found by their title, but their text is never read.
            lines = None if sensitive(row) else texts.lines(row)
            body = "\n".join(text for _, text in lines).casefold() if lines else ""
            if points := score(row, body, keywords):
                ranked.append((points, row, lines))
        ranked.sort(key=lambda item: (-item[0][0], -item[0][1]))
        return {
            "status": "found" if ranked else "not_found",
            "terms": keywords,
            "total": len(ranked),
            "results": [result(row, lines, keywords) for _, row, lines in ranked[:MAX_RESULTS]],
        }

    def readable_row(conn, user, document_id):
        row = conn.execute(ROWS + " AND d.id=?", (document_id,)).fetchone()
        if not row or not can_read(conn, user, row, now()):
            raise HTTPException(404, "자료를 찾을 수 없거나 열람 권한이 없습니다.")
        return row

    @app.post("/api/knowledge/summary")
    def summary(data: SummaryRequest, request: Request, user=Depends(actor), conn=Depends(db)):
        question = clean_question(data.question)
        row = readable_row(conn, user, data.document_id)
        base = {"document_id": row["id"], "version": row["current_version"]}
        if sensitive(row):
            return base | {
                "method": "none",
                "note": "개인정보·영수증·개별 지출 자료는 AI 요약에서 제외합니다. 자료실에서 직접 확인해 주세요.",
            }
        lines = texts.lines(row)
        if not lines:
            return base | {
                "method": "none",
                "note": "이 형식은 본문을 읽지 못해 요약할 수 없습니다. 자료실에서 직접 열어 확인해 주세요.",
            }
        keywords = terms(question)
        result = (
            summarizer.summarize(question, row["title"], model_text(lines, keywords)) if summarizer else None
        )
        method = "model" if result else "extract"
        result = masked(result or extract_summary(lines, keywords, row["title"]))
        # The model can take a while. Recheck the session and access before returning any text.
        user = actor(request, conn)
        readable_row(conn, user, data.document_id)
        return base | {"method": method, **result}
