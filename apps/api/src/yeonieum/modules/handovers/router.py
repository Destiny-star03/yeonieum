"""Yearly and midterm handovers with recipient-only mandatory acknowledgements.

2026-12-13 (C-44): a handover is written and sent like a letter. The sender picks the recipient,
writes a message, attaches library files and adds tasks; the recipient reads it in their inbox,
downloads the attachments, checks each item and completes the handover. An attachment is pinned
to the file version that was sent, and the recipient may download it through the handover even
before their role starts and without library access to it. Private files cannot be attached.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.modules.access.policy import unit
from yeonieum.modules.budgets.policy import is_head, live_organization, org_roles
from yeonieum.modules.documents.policy import can_read

KST = timezone(timedelta(hours=9))
MAX_ATTACHMENTS = 30
MAX_TASKS = 30


class NewHandover(BaseModel):
    org_id: str
    year: int = Field(ge=2000, le=2200)
    from_user_id: str
    to_user_id: str
    title: str = Field(min_length=2, max_length=180)


class NewItem(BaseModel):
    kind: str
    reference_id: str | None = None
    title: str = Field(min_length=2, max_length=250)
    required: bool = True
    expected_revision: int = Field(ge=1)


class Change(BaseModel):
    expected_revision: int = Field(ge=1)


class Task(BaseModel):
    title: str = Field(min_length=2, max_length=250)
    required: bool = True


class Letter(BaseModel):
    org_id: str = Field(min_length=1, max_length=64)
    from_user_id: str | None = Field(default=None, max_length=64)
    to_user_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=2, max_length=180)
    message: str = Field(default="", max_length=5000)
    documents: list[str] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)
    tasks: list[Task] = Field(default_factory=list, max_length=MAX_TASKS)


ITEM_INSERT = """INSERT INTO handover_items
                   (id,handover_id,kind,reference_id,title,required,created_by,created_at,version)
                 VALUES (?,?,?,?,?,?,?,?,?)"""


def install_handover_routes(app, db, actor, now, store=None):
    def handover_access(conn, user, org_id):
        return live_organization(conn, org_id) and (
            bool(user["is_admin"]) or bool(org_roles(conn, user, org_id, now()))
        )

    def eligible(conn, user_id, org_id, future=False):
        person = conn.execute(
            "SELECT * FROM users WHERE id=? AND active=1 AND email_verified=1", (user_id,)
        ).fetchone()
        if not person:
            return False
        if future:
            return any(
                row["revoked_at"] is None
                and datetime.fromisoformat(row["ends_at"]) > now()
                and unit(conn, row["unit_id"])["org_id"] == org_id
                for row in conn.execute("SELECT * FROM assignments WHERE user_id=?", (user_id,))
            )
        return bool(org_roles(conn, dict(person), org_id, now()))

    def party(user, row):
        return user["id"] in {row["from_user_id"], row["to_user_id"]}

    def visible(conn, user, row):
        return bool(user["is_admin"] or is_head(conn, user, row["org_id"], now()) or party(user, row))

    def reachable(conn, user, row):
        """Sender and recipient keep their letter even when a role has not started or has ended;
        the teacher and the organization head see every handover of the organization."""
        if not live_organization(conn, row["org_id"]):
            return False
        return party(user, row) or (handover_access(conn, user, row["org_id"]) and visible(conn, user, row))

    def handover(conn, ident, user):
        row = conn.execute("SELECT * FROM handovers WHERE id=?", (ident,)).fetchone()
        if not row or not reachable(conn, user, row):
            raise HTTPException(404, "인수인계를 찾을 수 없습니다.")
        return dict(row)

    def can_prepare(conn, user, row):
        return bool(
            user["is_admin"]
            or is_head(conn, user, row["org_id"], now())
            or (row["from_user_id"] == user["id"] and org_roles(conn, user, row["org_id"], now()))
        )

    def can_choose_sender(conn, user, org_id):
        return bool(user["is_admin"] or is_head(conn, user, org_id, now()))

    def name(conn, ident):
        found = conn.execute("SELECT name FROM users WHERE id=?", (ident,)).fetchone()
        return found[0] if found else ""

    def attachment(conn, user, item):
        """File details of a document item for the reader; None for tasks and settlements."""
        if item["kind"] != "document":
            return None
        document = conn.execute("SELECT * FROM documents WHERE id=?", (item["reference_id"],)).fetchone()
        number = item["version"] or (document["current_version"] if document else None)
        saved = (
            conn.execute(
                "SELECT filename,size FROM document_versions WHERE document_id=? AND version=?",
                (item["reference_id"], number),
            ).fetchone()
            if document
            else None
        )
        return {
            "version": number,
            "filename": saved["filename"] if saved else None,
            "size": saved["size"] if saved else None,
            "available": bool(saved and not document["purged_at"]),
            # Opening it in the library still needs ordinary library access.
            "in_library": bool(
                document
                and not document["deleted_at"]
                and not document["purged_at"]
                and can_read(conn, user, document, now())
            ),
        }

    def serialize(conn, row, user=None):
        items = []
        for item in conn.execute(
            "SELECT * FROM handover_items WHERE handover_id=? ORDER BY created_at,id", (row["id"],)
        ):
            check = conn.execute("SELECT * FROM handover_checks WHERE item_id=?", (item["id"],)).fetchone()
            items.append(
                {
                    **dict(item),
                    "checked_by": check["checked_by"] if check else None,
                    "checked_at": check["checked_at"] if check else None,
                    "file": attachment(conn, user, item) if user else None,
                }
            )
        organization = conn.execute("SELECT name FROM units WHERE id=?", (row["org_id"],)).fetchone()
        return {
            **dict(row),
            "org_name": organization[0] if organization else "",
            "from_name": name(conn, row["from_user_id"]),
            "to_name": name(conn, row["to_user_id"]),
            "items": items,
            "checked": sum(1 for item in items if item["checked_at"]),
        }

    def insert_item(conn, user, ident, kind, reference_id, title, required, version, at=None):
        item_id = str(uuid4())
        conn.execute(
            ITEM_INSERT,
            (
                item_id,
                ident,
                kind,
                reference_id,
                title.strip(),
                int(required),
                user["id"],
                stamp(at or now()),
                version,
            ),
        )
        return item_id

    def attachable(conn, user, org_id, document_id):
        document = conn.execute(
            "SELECT * FROM documents WHERE id=? AND org_id=? AND deleted_at IS NULL",
            (document_id, org_id),
        ).fetchone()
        # A private file is the owner's alone; sending it would widen its sharing (C-40).
        if not document or document["audience"] == "private" or not can_read(conn, user, document, now()):
            return None
        return document

    @app.get("/api/handovers/options")
    def options(user=Depends(actor), conn=Depends(db)):
        orgs = [
            {
                "id": r["id"],
                "name": r["name"],
                "choose_sender": can_choose_sender(conn, user, r["id"]),
            }
            for r in conn.execute("SELECT * FROM units WHERE kind='organization' AND active=1 ORDER BY name")
            if handover_access(conn, user, r["id"])
        ]
        everyone = conn.execute(
            "SELECT id,name FROM users WHERE active=1 AND email_verified=1 ORDER BY name"
        ).fetchall()
        people = {
            org["id"]: [
                {"id": r["id"], "name": r["name"]}
                for r in everyone
                if eligible(conn, r["id"], org["id"], True)
            ]
            for org in orgs
        }
        senders = {
            org["id"]: [
                {"id": r["id"], "name": r["name"]} for r in everyone if eligible(conn, r["id"], org["id"])
            ]
            for org in orgs
        }
        for org in orgs:
            # Sendable when an allowed sender (anyone current for the teacher or head, otherwise
            # the user) has at least one other person to receive it.
            allowed = [
                sender for sender in senders[org["id"]] if org["choose_sender"] or sender["id"] == user["id"]
            ]
            org["can_send"] = any(
                person["id"] != sender["id"] for sender in allowed for person in people[org["id"]]
            )
        return {"organizations": orgs, "people": people, "senders": senders}

    @app.get("/api/handovers")
    def listing(org_id: str = "", year: int | None = None, user=Depends(actor), conn=Depends(db)):
        result = []
        for row in conn.execute("SELECT * FROM handovers ORDER BY created_at DESC,id"):
            if org_id and row["org_id"] != org_id or year and row["year"] != year:
                continue
            if reachable(conn, user, row):
                result.append(serialize(conn, row, user))
        return result

    @app.get("/api/handovers/mailbox")
    def mailbox(user=Depends(actor), conn=Depends(db)):
        """Received, sent and (for the teacher and heads) every other handover they oversee."""
        boxes = {"inbox": [], "sent": [], "others": []}
        for row in conn.execute("SELECT * FROM handovers ORDER BY created_at DESC,id"):
            if not reachable(conn, user, row):
                continue
            entry = serialize(conn, row, user)
            if row["to_user_id"] == user["id"]:
                boxes["inbox"].append(entry)
            elif user["id"] in {row["from_user_id"], row["created_by"]}:
                boxes["sent"].append(entry)
            else:
                boxes["others"].append(entry)
        boxes["unread"] = sum(1 for entry in boxes["inbox"] if not entry["read_at"])
        return boxes

    @app.get("/api/handovers/unread")
    def unread(user=Depends(actor), conn=Depends(db)):
        rows = conn.execute(
            "SELECT * FROM handovers WHERE to_user_id=? AND read_at IS NULL", (user["id"],)
        ).fetchall()
        return {"count": sum(1 for row in rows if live_organization(conn, row["org_id"]))}

    @app.get("/api/handovers/reference-options")
    def reference_options(org_id: str, user=Depends(actor), conn=Depends(db)):
        if not handover_access(conn, user, org_id):
            raise HTTPException(404, "단체를 찾을 수 없습니다.")
        documents = [
            {
                "id": r["id"],
                "title": r["title"],
                "filename": r["filename"],
                "academic_year": r["academic_year"],
                "folder": r["folder_name"],
            }
            for r in conn.execute(
                """SELECT d.*, v.filename, f.name AS folder_name FROM documents d
                   JOIN document_versions v ON v.document_id=d.id AND v.version=d.current_version
                   LEFT JOIN document_folders f ON f.id=d.folder_id
                   WHERE d.org_id=? AND d.deleted_at IS NULL AND d.audience<>'private'
                   ORDER BY d.updated_at DESC""",
                (org_id,),
            )
            if can_read(conn, user, r, now())
        ]
        settlements = [
            {"id": r["id"], "title": f"{r['year']}년 확정 정산"}
            for r in conn.execute(
                "SELECT id,year FROM settlement_snapshots WHERE org_id=? ORDER BY year DESC", (org_id,)
            )
        ]
        return {"documents": documents, "settlements": settlements}

    def check_parties(conn, user, org_id, from_user_id, to_user_id):
        if not handover_access(conn, user, org_id):
            raise HTTPException(404, "단체를 찾을 수 없습니다.")
        if not (can_choose_sender(conn, user, org_id) or user["id"] == from_user_id):
            raise HTTPException(403, "이 단체의 인계 담당자가 아닙니다.")
        if (
            from_user_id == to_user_id
            or not eligible(conn, from_user_id, org_id)
            or not eligible(conn, to_user_id, org_id, True)
        ):
            raise HTTPException(422, "현재 인계자와 후임 담당자를 확인해 주세요.")

    @app.post("/api/handovers")
    def create(data: NewHandover, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            check_parties(conn, user, data.org_id, data.from_user_id, data.to_user_id)
            ident = str(uuid4())
            conn.execute(
                "INSERT INTO handovers(id,org_id,year,from_user_id,to_user_id,title,created_by,created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    ident,
                    data.org_id,
                    data.year,
                    data.from_user_id,
                    data.to_user_id,
                    data.title.strip(),
                    user["id"],
                    stamp(now()),
                ),
            )
            audit(conn, user, data.org_id, "handover.created", ident, data.model_dump())
        return {"id": ident}

    @app.post("/api/handovers/send")
    def send(data: Letter, user=Depends(actor), conn=Depends(db)):
        """Write and send in one step: nothing half-made is ever left in someone's inbox."""
        sender = data.from_user_id or user["id"]
        documents = list(dict.fromkeys(data.documents))
        if not documents and not data.tasks:
            raise HTTPException(422, "전달할 자료나 할 일을 하나 이상 넣어 주세요.")
        with transaction(conn):
            check_parties(conn, user, data.org_id, sender, data.to_user_id)
            attached = []
            for document_id in documents:
                document = attachable(conn, user, data.org_id, document_id)
                if not document:
                    raise HTTPException(404, "첨부할 수 없는 자료가 있습니다. 목록을 새로고침해 주세요.")
                attached.append(document)
            ident, sent_at = str(uuid4()), now()
            conn.execute(
                """INSERT INTO handovers(id,org_id,year,from_user_id,to_user_id,title,created_by,created_at,message)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    ident,
                    data.org_id,
                    sent_at.astimezone(KST).year,
                    sender,
                    data.to_user_id,
                    data.title.strip(),
                    user["id"],
                    stamp(sent_at),
                    data.message.strip(),
                ),
            )
            # Items are listed by created_at, so one letter's items get one microsecond each to
            # keep the order they were written in: attachments first, then tasks.
            entries = [("document", d["id"], d["title"], True, d["current_version"]) for d in attached] + [
                ("task", None, task.title, task.required, None) for task in data.tasks
            ]
            for index, entry in enumerate(entries):
                insert_item(conn, user, ident, *entry, at=sent_at + timedelta(microseconds=index))
            audit(
                conn,
                user,
                data.org_id,
                "handover.sent",
                ident,
                {"to_user_id": data.to_user_id, "documents": documents, "tasks": len(data.tasks)},
            )
        return {"id": ident}

    @app.get("/api/handovers/{ident}")
    def detail(ident: str, user=Depends(actor), conn=Depends(db)):
        return serialize(conn, handover(conn, ident, user), user)

    @app.post("/api/handovers/{ident}/read")
    def mark_read(ident: str, user=Depends(actor), conn=Depends(db)):
        """Opening a received handover. It does not change the revision, so a reader's open
        never makes someone else's pending check fail."""
        with transaction(conn):
            row = handover(conn, ident, user)
            if row["to_user_id"] == user["id"] and not row["read_at"]:
                conn.execute("UPDATE handovers SET read_at=? WHERE id=?", (stamp(now()), ident))
        return {"ok": True}

    @app.get("/api/handovers/{ident}/items/{item_id}/file")
    def attachment_file(ident: str, item_id: str, user=Depends(actor), conn=Depends(db)):
        if store is None:
            raise HTTPException(404, "첨부 자료를 찾을 수 없습니다.")
        with transaction(conn):
            row = handover(conn, ident, user)
            item = conn.execute(
                "SELECT * FROM handover_items WHERE id=? AND handover_id=? AND kind='document'",
                (item_id, ident),
            ).fetchone()
            document = (
                conn.execute("SELECT * FROM documents WHERE id=?", (item["reference_id"],)).fetchone()
                if item
                else None
            )
            if not document or document["purged_at"]:
                raise HTTPException(404, "첨부 자료가 영구 삭제되었거나 찾을 수 없습니다.")
            saved = conn.execute(
                "SELECT * FROM document_versions WHERE document_id=? AND version=?",
                (document["id"], item["version"] or document["current_version"]),
            ).fetchone()
            if not saved:
                raise HTTPException(404, "첨부 자료를 찾을 수 없습니다.")
            response = store.response(
                saved,
                media_type="application/octet-stream",
                filename=saved["filename"],
                content_disposition_type="attachment",
                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            )
            audit(
                conn,
                user,
                row["org_id"],
                "handover.attachment-downloaded",
                item_id,
                {"handover_id": ident, "document_id": document["id"], "version": saved["version"]},
            )
        return response

    @app.post("/api/handovers/{ident}/items")
    def add_item(ident: str, data: NewItem, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = handover(conn, ident, user)
            if not can_prepare(conn, user, row) or row["completed_at"]:
                raise HTTPException(403, "인계 항목을 추가할 수 없습니다.")
            if row["revision"] != data.expected_revision:
                raise HTTPException(409, "인수인계를 새로고침해 주세요.")
            if data.kind not in {"task", "document", "settlement"}:
                raise HTTPException(422, "업무·자료·정산 항목 중에서 선택해 주세요.")
            if data.kind == "task" and data.reference_id:
                raise HTTPException(422, "업무 메모에는 참조 ID를 넣지 않습니다.")
            if data.kind != "task" and not data.reference_id:
                raise HTTPException(422, "자료 또는 정산 ID가 필요합니다.")
            version = None
            if data.kind == "document":
                document = attachable(conn, user, row["org_id"], data.reference_id)
                if not document:
                    raise HTTPException(404, "연결할 자료를 찾을 수 없습니다.")
                version = document["current_version"]
            if (
                data.kind == "settlement"
                and not conn.execute(
                    "SELECT 1 FROM settlement_snapshots WHERE id=? AND org_id=?",
                    (data.reference_id, row["org_id"]),
                ).fetchone()
            ):
                raise HTTPException(404, "연결할 정산을 찾을 수 없습니다.")
            item_id = insert_item(
                conn, user, ident, data.kind, data.reference_id, data.title, data.required, version
            )
            conn.execute("UPDATE handovers SET revision=revision+1 WHERE id=?", (ident,))
            audit(
                conn,
                user,
                row["org_id"],
                "handover.item-added",
                item_id,
                {"handover_id": ident, **data.model_dump()},
            )
        return {"id": item_id}

    @app.post("/api/handovers/{ident}/items/{item_id}/check")
    def check_item(ident: str, item_id: str, data: Change, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = handover(conn, ident, user)
            if row["to_user_id"] != user["id"] or row["completed_at"]:
                raise HTTPException(403, "인수자만 항목을 확인할 수 있습니다.")
            if row["revision"] != data.expected_revision:
                raise HTTPException(409, "인수인계를 새로고침해 주세요.")
            if not conn.execute(
                "SELECT 1 FROM handover_items WHERE id=? AND handover_id=?", (item_id, ident)
            ).fetchone():
                raise HTTPException(404, "인수 항목을 찾을 수 없습니다.")
            if conn.execute("SELECT 1 FROM handover_checks WHERE item_id=?", (item_id,)).fetchone():
                raise HTTPException(409, "이미 확인한 항목입니다.")
            conn.execute("INSERT INTO handover_checks VALUES (?,?,?)", (item_id, user["id"], stamp(now())))
            conn.execute("UPDATE handovers SET revision=revision+1 WHERE id=?", (ident,))
            audit(conn, user, row["org_id"], "handover.item-checked", item_id, {"handover_id": ident})
        return {"ok": True}

    @app.post("/api/handovers/{ident}/complete")
    def complete(ident: str, data: Change, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = handover(conn, ident, user)
            if row["to_user_id"] != user["id"] or row["completed_at"]:
                raise HTTPException(403, "인수자만 완료할 수 있습니다.")
            if row["revision"] != data.expected_revision:
                raise HTTPException(409, "인수인계를 새로고침해 주세요.")
            if not conn.execute("SELECT 1 FROM handover_items WHERE handover_id=?", (ident,)).fetchone():
                raise HTTPException(409, "인계 항목을 먼저 등록해 주세요.")
            if conn.execute(
                "SELECT 1 FROM handover_items i LEFT JOIN handover_checks c ON c.item_id=i.id WHERE i.handover_id=? AND i.required=1 AND c.item_id IS NULL LIMIT 1",
                (ident,),
            ).fetchone():
                raise HTTPException(409, "필수 인수 확인이 남아 있습니다.")
            conn.execute(
                "UPDATE handovers SET completed_by=?,completed_at=?,revision=revision+1 WHERE id=?",
                (user["id"], stamp(now()), ident),
            )
            audit(conn, user, row["org_id"], "handover.completed", ident, {"year": row["year"]})
        return {"ok": True}
