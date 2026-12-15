"""Private streamed uploads and authenticated downloads with current authorization."""

import asyncio
import hashlib
import json
from datetime import timedelta, timezone
from uuid import uuid4

from fastapi import Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.modules.access.policy import unit
from yeonieum.modules.documents.folders import (
    can_view_folder,
    find_or_create_shared_folder,
    folder_for,
    install_folder_routes,
    validate_folder,
)
from yeonieum.modules.documents.policy import (
    can_manage,
    can_move,
    can_read,
    creation_options,
    organization_access,
    validate_audience,
)
from yeonieum.modules.documents.preview import file_preview
from yeonieum.modules.documents.print_preview import PrintPreview
from yeonieum.modules.documents.reader import READER_ERRORS, read_content, read_page
from yeonieum.modules.documents.schemas import (
    MAX_FILE_SIZE,
    Change,
    Favorite,
    Metadata,
    Move,
    MoveInto,
    RestoreVersion,
    Update,
    Upload,
)
from yeonieum.modules.documents.storage import (
    EXTENSIONS,
    FileStore,
    checksum,
    valid_filename,
    validate_content,
)
from yeonieum.modules.notifications.service import DOCUMENT_EVENT, document_event


def install_document_routes(app, db, actor, now, store: FileStore, outbox):
    print_preview = PrintPreview(store.root)
    install_folder_routes(app, db, actor, now)

    def document(conn, ident, user, manage=False, include_trash=False):
        row = conn.execute("SELECT * FROM documents WHERE id=?", (ident,)).fetchone()
        if (
            not row
            or row["purged_at"]
            or not (can_manage if manage else can_read)(conn, user, row, now())
            or (row["deleted_at"] and not include_trash)
        ):
            raise HTTPException(404, "자료가 없거나 현재 접근할 수 없습니다.")
        return dict(row)

    def version(conn, ident, number):
        row = conn.execute(
            "SELECT * FROM document_versions WHERE document_id=? AND version=?", (ident, number)
        ).fetchone()
        if not row:
            raise HTTPException(404, "자료 버전을 찾을 수 없습니다.")
        return dict(row)

    def check_revision(row, revision):
        if row["revision"] != revision:
            raise HTTPException(
                409, "다른 변경이 먼저 저장되었습니다. 자료를 새로고침한 뒤 다시 시도해 주세요."
            )

    def serialize(conn, row, user):
        latest = version(conn, row["id"], row["current_version"])
        return {
            **dict(row),
            "org_name": unit(conn, row["org_id"])["name"],
            "unit_name": unit(conn, row["unit_id"])["name"],
            "can_manage": can_manage(conn, user, row, now()),
            "can_move": can_move(conn, user, row, now()),
            "filename": latest["filename"],
            "size": latest["size"],
            # Favorites are personal: each person sees only their own star.
            "is_favorite": conn.execute(
                "SELECT 1 FROM document_favorites WHERE user_id=? AND document_id=?", (user["id"], row["id"])
            ).fetchone()
            is not None,
            "folder_name": conn.execute(
                "SELECT name FROM document_folders WHERE id=?", (row["folder_id"],)
            ).fetchone()[0]
            if row["folder_id"]
            else None,
        }

    def validate_metadata(conn, user, metadata):
        target = unit(conn, metadata.unit_id)
        validate_audience(conn, user, target, metadata.audience, now())
        validate_folder(
            conn,
            metadata.folder_id,
            user,
            now(),
            org_id=target["org_id"],
            academic_year=metadata.academic_year,
            audience=metadata.audience,
        )
        return target

    @app.get("/api/documents/options")
    def options(user=Depends(actor), conn=Depends(db)):
        instant = now()
        available = creation_options(conn, user, instant)
        organizations = {row["org_id"] for row in available}
        shared = {ident for ident in organizations if organization_access(conn, user, ident, instant)}
        years = {instant.astimezone(timezone(timedelta(hours=9))).year}
        for row in conn.execute("SELECT * FROM documents WHERE deleted_at IS NULL"):
            if can_read(conn, user, row, instant):
                years.add(row["academic_year"])
                organizations.add(row["org_id"])
                if row["audience"] != "private":
                    shared.add(row["org_id"])
        for row in conn.execute("SELECT * FROM document_folders"):
            if can_view_folder(conn, row, user, instant):
                years.add(row["academic_year"])
                organizations.add(row["org_id"])
                if row["audience"] == "organization":
                    shared.add(row["org_id"])
        return {
            "units": available,
            "organizations": [
                {"id": ident, "name": unit(conn, ident)["name"], "can_read_shared": ident in shared}
                for ident in sorted(organizations)
            ],
            "extensions": sorted(EXTENSIONS),
            "max_size": MAX_FILE_SIZE,
            "years": sorted(years, reverse=True),
        }

    @app.get("/api/documents")
    def listing(
        q: str = Query(default="", max_length=150),
        org_id: str = Query(default="", max_length=100),
        academic_year: int | None = Query(default=None, ge=1900, le=2200),
        category: str = Query(default="", max_length=120),
        folder: str = Query(default="", max_length=120),
        event: str = Query(default="", max_length=120),
        folder_id: str | None = Query(default=None, max_length=100),
        folder_group: str = Query(default="", max_length=100),
        audience: str = Query(default="all", pattern="^(all|private|organization)$"),
        file_type: str = Query(default="", max_length=12),
        sort: str = Query(default="updated", pattern="^(updated|name|size)$"),
        descending: bool = True,
        trash: bool = False,
        favorite: bool = False,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=100),
        user=Depends(actor),
        conn=Depends(db),
    ):
        if folder_id and folder_id != "root":
            folder_for(conn, folder_id, user, now())
        # A year-level folder name stands for that top-level shared folder in every organization.
        grouped = (
            {
                row["id"]
                for row in conn.execute(
                    """SELECT * FROM document_folders WHERE parent_id IS NULL AND audience='organization'
                       AND lower(name)=lower(?)""",
                    (folder_group.strip(),),
                )
                if (academic_year is None or row["academic_year"] == academic_year)
                and can_view_folder(conn, row, user, now())
            }
            if folder_group.strip()
            else None
        )
        query = q.strip().casefold()
        folders = (
            {row["id"]: row for row in conn.execute("SELECT id,parent_id,name FROM document_folders")}
            if query
            else {}
        )
        starred = (
            {
                r[0]
                for r in conn.execute(
                    "SELECT document_id FROM document_favorites WHERE user_id=?", (user["id"],)
                )
            }
            if favorite
            else set()
        )
        visible = []
        for row in conn.execute("SELECT * FROM documents ORDER BY updated_at DESC,id"):
            if favorite and row["id"] not in starred:
                continue
            # Permission and state filters precede counts, search and pagination.
            if (
                row["purged_at"]
                or bool(row["deleted_at"]) != trash
                or not (can_manage if trash else can_read)(conn, user, row, now())
            ):
                continue
            if org_id and row["org_id"] != org_id or academic_year and row["academic_year"] != academic_year:
                continue
            if folder_id is not None and (row["folder_id"] or "root") != folder_id:
                continue
            if grouped is not None and row["folder_id"] not in grouped:
                continue
            if (
                audience == "private"
                and row["audience"] != "private"
                or audience == "organization"
                and row["audience"] == "private"
            ):
                continue
            if any(
                value and value.casefold() not in row[key].casefold()
                for key, value in [("category", category), ("folder", folder), ("event", event)]
            ):
                continue
            item = serialize(conn, row, user)
            extension = item["filename"].rsplit(".", 1)[-1].lower()
            groups = {
                "pdf": {"pdf"},
                "text": {"txt", "csv"},
                "document": {"docx", "hwp", "hwpx"},
                "slides": {"pptx"},
                "sheet": {"xlsx"},
                "image": {"png", "jpg", "jpeg"},
            }
            if file_type and extension not in groups.get(file_type, set()):
                continue
            if query:
                names = []
                parent_id = row["folder_id"]
                while parent_id in folders and len(names) < len(folders):
                    parent = folders[parent_id]
                    names.append(parent["name"])
                    parent_id = parent["parent_id"]
                text = [item[key] for key in ("title", "description", "filename", "folder")]
                if query not in " ".join([*text, *reversed(names)]).casefold():
                    continue
            visible.append(item)
        visible.sort(
            key=lambda item: item[{"updated": "updated_at", "name": "title", "size": "size"}[sort]],
            reverse=descending,
        )
        return {"items": visible[offset : offset + limit], "total": len(visible)}

    @app.post("/api/documents/uploads", status_code=201)
    def prepare(data: Upload, user=Depends(actor), conn=Depends(db)):
        valid_filename(data.filename)
        with transaction(conn):
            if data.document_id:
                if data.metadata is not None or data.expected_revision is None:
                    raise HTTPException(422, "새 버전은 현재 자료 개정 번호로 등록해 주세요.")
                row = document(conn, data.document_id, user, manage=True)
                check_revision(row, data.expected_revision)
            elif data.metadata is None or data.expected_revision is not None:
                raise HTTPException(422, "새 자료의 분류 정보를 입력해 주세요.")
            else:
                validate_metadata(conn, user, data.metadata)
            ident = uuid4().hex
            conn.execute(
                "INSERT INTO document_uploads (id,user_id,document_id,metadata,filename,expected_size,expected_checksum,expected_revision,state,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    user["id"],
                    data.document_id,
                    json.dumps(
                        {
                            "metadata": data.metadata.model_dump() if data.metadata else None,
                            "note": data.note,
                        },
                        ensure_ascii=False,
                    ),
                    data.filename,
                    data.size,
                    data.checksum,
                    data.expected_revision,
                    "PENDING",
                    stamp(now()),
                    stamp(now() + timedelta(minutes=30)),
                ),
            )
        direct = store.direct_upload(ident, data.size)
        return {"id": ident, "state": "PENDING", **({"direct": direct} if direct else {})}

    @app.get("/api/documents/uploads/{upload_id}")
    def upload_status(upload_id: str, user=Depends(actor), conn=Depends(db)):
        row = conn.execute(
            "SELECT * FROM document_uploads WHERE id=? AND user_id=?", (upload_id, user["id"])
        ).fetchone()
        if not row:
            raise HTTPException(404, "업로드 요청을 찾을 수 없습니다.")
        if row["document_id"]:
            document(conn, row["document_id"], user, manage=True)
        else:
            validate_metadata(conn, user, Metadata(**json.loads(row["metadata"])["metadata"]))
        expired = row["expires_at"] <= stamp(now())
        # A resumed pending upload gets a fresh S3 form: the first one lasts only a few minutes.
        direct = (
            store.direct_upload(row["id"], row["expected_size"])
            if row["state"] == "PENDING" and not expired
            else None
        )
        return {
            **{k: row[k] for k in ["id", "state", "error", "result_id", "expires_at"]},
            "expired": expired,
            **({"direct": direct} if direct else {}),
        }

    @app.put("/api/documents/uploads/{upload_id}/content")
    async def upload_content(upload_id: str, request: Request, user=Depends(actor), conn=Depends(db)):
        return await receive(
            upload_id, request, user, conn, request.stream(), request.headers.get("content-length")
        )

    @app.post("/api/documents/uploads/{upload_id}/complete")
    async def upload_complete(upload_id: str, request: Request, user=Depends(actor), conn=Depends(db)):
        """After the browser posted the file straight to S3: verify it like a streamed upload."""
        if store.client is None:
            raise HTTPException(404, "이 환경에서는 파일을 서버로 직접 보내 주세요.")
        store.staging_key(upload_id)

        async def staged():
            length, body = await run_in_threadpool(store.open_staged, upload_id)
            try:
                if length > MAX_FILE_SIZE:
                    raise HTTPException(413, "파일은 최대 200 MiB이며 등록한 크기와 같아야 합니다.")
                while chunk := await run_in_threadpool(body.read, 256 * 1024):
                    yield chunk
            finally:
                await run_in_threadpool(body.close)

        try:
            return await receive(upload_id, request, user, conn, staged(), None)
        finally:
            await run_in_threadpool(store.drop_staged, upload_id)

    async def receive(upload_id, request, user, conn, chunks, declared):
        with transaction(conn):
            saved = conn.execute(
                "SELECT * FROM document_uploads WHERE id=? AND user_id=?", (upload_id, user["id"])
            ).fetchone()
            if not saved:
                raise HTTPException(404, "업로드 요청을 찾을 수 없습니다.")
            saved = dict(saved)
            if saved["state"] != "PENDING" or saved["expires_at"] <= stamp(now()):
                raise HTTPException(409, "이미 처리했거나 만료된 업로드입니다. 새로 등록해 주세요.")
            payload = json.loads(saved["metadata"])
            if saved["document_id"]:
                row = document(conn, saved["document_id"], user, manage=True)
                check_revision(row, saved["expected_revision"])
            else:
                validate_metadata(conn, user, Metadata(**payload["metadata"]))
            conn.execute("UPDATE document_uploads SET state='PROCESSING' WHERE id=?", (upload_id,))
        key = uuid4().hex
        path = store.path(key)
        committed = False
        try:
            if declared is not None and (not declared.isdigit() or int(declared) != saved["expected_size"]):
                raise HTTPException(422, "전송 크기가 등록한 파일 크기와 다릅니다.")
            store.root.mkdir(parents=True, exist_ok=True)
            size = 0
            with path.open("xb") as output:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_FILE_SIZE or size > saved["expected_size"]:
                        raise HTTPException(413, "파일은 최대 200 MiB이며 등록한 크기와 같아야 합니다.")
                    await run_in_threadpool(output.write, chunk)
            if (
                size != saved["expected_size"]
                or await run_in_threadpool(checksum, path) != saved["expected_checksum"]
            ):
                raise HTTPException(422, "파일 크기 또는 체크섬이 일치하지 않습니다. 다시 등록해 주세요.")
            await run_in_threadpool(validate_content, path, saved["filename"], max_unpacked=2 * MAX_FILE_SIZE)
            await run_in_threadpool(store.publish, key, saved["expected_checksum"])
            with transaction(conn):
                # A role/account/unit/share may have changed while bytes were in flight.
                current_user = conn.execute(
                    "SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id WHERE u.id=? AND u.active=1 AND u.email_verified=1 AND s.token_hash=? AND s.expires_at>?",
                    (
                        user["id"],
                        hashlib.sha256(request.cookies.get("yeonieum_session", "").encode()).hexdigest(),
                        stamp(now()),
                    ),
                ).fetchone()
                if not current_user:
                    raise HTTPException(403, "계정의 현재 권한이 종료되었습니다.")
                if saved["expires_at"] <= stamp(now()):
                    raise HTTPException(409, "업로드 요청이 만료되었습니다.")
                if saved["document_id"]:
                    row = document(conn, saved["document_id"], dict(current_user), manage=True)
                    check_revision(row, saved["expected_revision"])
                    ident, number, org_id = row["id"], row["current_version"] + 1, row["org_id"]
                    conn.execute(
                        "UPDATE documents SET current_version=?,revision=revision+1,updated_at=? WHERE id=?",
                        (number, stamp(now()), ident),
                    )
                else:
                    metadata = Metadata(**payload["metadata"])
                    target = validate_metadata(conn, dict(current_user), metadata)
                    ident, number, org_id = str(uuid4()), 1, target["org_id"]
                    conn.execute(
                        "INSERT INTO documents (id,org_id,unit_id,title,description,academic_year,category,folder,event,audience,created_by,created_at,updated_at,folder_id,current_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                        (
                            ident,
                            org_id,
                            metadata.unit_id,
                            metadata.title,
                            metadata.description,
                            metadata.academic_year,
                            metadata.category,
                            metadata.folder,
                            metadata.event,
                            metadata.audience,
                            user["id"],
                            stamp(now()),
                            stamp(now()),
                            metadata.folder_id,
                        ),
                    )
                conn.execute(
                    "INSERT INTO document_versions VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        ident,
                        number,
                        key,
                        saved["filename"],
                        size,
                        saved["expected_checksum"],
                        user["id"],
                        stamp(now()),
                        payload["note"],
                    ),
                )
                conn.execute(
                    "UPDATE document_uploads SET state='READY',result_id=? WHERE id=?", (ident, upload_id)
                )
                audit(conn, user, org_id, "document.version-added", ident, {"version": number, "size": size})
                outbox.record(
                    conn, DOCUMENT_EVENT, document_event(conn, user["id"], ident, f"version:{number}"), now()
                )
            committed = True
            return {"id": ident, "version": number, "state": "READY"}
        except (Exception, asyncio.CancelledError) as exc:
            with transaction(conn):
                conn.execute(
                    "UPDATE document_uploads SET state='REJECTED',error=? WHERE id=?",
                    (
                        exc.detail
                        if isinstance(exc, HTTPException) and isinstance(exc.detail, str)
                        else "파일 저장에 실패했습니다. 다시 등록해 주세요.",
                        upload_id,
                    ),
                )
            raise
        finally:
            if not committed or store.client is not None:
                path.unlink(missing_ok=True)

    @app.get("/api/documents/{document_id}")
    def detail(document_id: str, user=Depends(actor), conn=Depends(db)):
        row = document(conn, document_id, user, include_trash=True)
        if row["deleted_at"] and not can_manage(conn, user, row, now()):
            raise HTTPException(404, "자료가 없거나 현재 접근할 수 없습니다.")
        versions = [
            {k: r[k] for k in ["version", "filename", "size", "checksum", "created_at", "note"]}
            for r in conn.execute(
                "SELECT * FROM document_versions WHERE document_id=? ORDER BY version DESC", (document_id,)
            )
        ]
        return {**serialize(conn, row, user), "versions": versions}

    @app.post("/api/documents/{document_id}/metadata")
    def edit(document_id: str, data: Update, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = document(conn, document_id, user, manage=True)
            check_revision(row, data.expected_revision)
            if data.metadata.unit_id != row["unit_id"]:
                raise HTTPException(422, "자료의 소유 범위는 변경할 수 없습니다.")
            if (row["audience"] == "private" or data.metadata.audience == "private") and row[
                "created_by"
            ] != user["id"]:
                raise HTTPException(403, "개인 보관 전환은 작성자만 할 수 있습니다.")
            validate_metadata(conn, user, data.metadata)
            values = data.metadata.model_dump(exclude={"unit_id"})
            conn.execute(
                "UPDATE documents SET title=?,description=?,academic_year=?,category=?,folder=?,event=?,audience=?,folder_id=?,revision=revision+1,updated_at=? WHERE id=?",
                (
                    *[
                        values[k]
                        for k in [
                            "title",
                            "description",
                            "academic_year",
                            "category",
                            "folder",
                            "event",
                            "audience",
                            "folder_id",
                        ]
                    ],
                    stamp(now()),
                    document_id,
                ),
            )
            audit_values = values
            if "private" in {row["audience"], data.metadata.audience}:
                audit_values = {k: values[k] for k in ("audience", "academic_year", "folder_id")}
            audit(
                conn,
                user,
                row["org_id"],
                "document.metadata-updated",
                document_id,
                {"before": {k: row[k] for k in audit_values}, "after": audit_values},
            )
            if row["audience"] != data.metadata.audience:
                event = document_event(conn, user["id"], document_id, f"share:{row['revision'] + 1}", row)
                outbox.record(conn, DOCUMENT_EVENT, event, now())
        return {"ok": True}

    @app.post("/api/documents/{document_id}/move")
    def move(document_id: str, data: Move, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = document(conn, document_id, user, manage=True)
            current_time = now()
            if not can_move(conn, user, row, current_time):
                raise HTTPException(403, "이 자료를 폴더로 이동할 권한이 없습니다.")
            if row["folder_id"] == data.folder_id:
                return {"ok": True}
            check_revision(row, data.expected_revision)
            validate_folder(
                conn,
                data.folder_id,
                user,
                current_time,
                org_id=row["org_id"],
                academic_year=row["academic_year"],
                audience=row["audience"],
            )
            conn.execute(
                "UPDATE documents SET folder_id=?,revision=revision+1,updated_at=? WHERE id=?",
                (data.folder_id, stamp(current_time), document_id),
            )
            audit(
                conn,
                user,
                row["org_id"],
                "document.moved",
                document_id,
                {"from_folder_id": row["folder_id"], "to_folder_id": data.folder_id},
            )
        return {"ok": True}

    @app.post("/api/documents/{document_id}/move-into")
    def move_into(document_id: str, data: MoveInto, user=Depends(actor), conn=Depends(db)):
        """Drop a file on a year-level folder name: it goes into that folder of its own
        organization, made there if missing. The file keeps its organization and readers."""
        with transaction(conn):
            row = document(conn, document_id, user, manage=True)
            instant = now()
            if not can_move(conn, user, row, instant):
                raise HTTPException(403, "이 자료를 폴더로 이동할 권한이 없습니다.")
            if row["audience"] == "private":
                raise HTTPException(422, "개인 보관 파일은 개인 폴더에만 넣을 수 있습니다.")
            check_revision(row, data.expected_revision)
            folder_id = find_or_create_shared_folder(
                conn,
                user,
                org_id=row["org_id"],
                academic_year=row["academic_year"],
                name=data.name,
                color=data.color,
                instant=instant,
            )
            if row["folder_id"] != folder_id:
                conn.execute(
                    "UPDATE documents SET folder_id=?,revision=revision+1,updated_at=? WHERE id=?",
                    (folder_id, stamp(instant), document_id),
                )
                audit(
                    conn,
                    user,
                    row["org_id"],
                    "document.moved",
                    document_id,
                    {"from_folder_id": row["folder_id"], "to_folder_id": folder_id},
                )
        return {"folder_id": folder_id}

    @app.post("/api/documents/{document_id}/favorite")
    def favorite_document(document_id: str, data: Favorite, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            # Starring needs current read access; it never widens what the person can open.
            document(conn, document_id, user)
            if data.favorite:
                conn.execute(
                    "INSERT INTO document_favorites VALUES (?,?,?) ON CONFLICT(user_id,document_id) DO NOTHING",
                    (user["id"], document_id, stamp(now())),
                )
            else:
                conn.execute(
                    "DELETE FROM document_favorites WHERE user_id=? AND document_id=?",
                    (user["id"], document_id),
                )
        return {"favorite": data.favorite}

    @app.post("/api/documents/{document_id}/trash")
    def trash_document(document_id: str, data: Change, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = document(conn, document_id, user, manage=True)
            check_revision(row, data.expected_revision)
            conn.execute(
                "UPDATE documents SET deleted_at=?,updated_at=?,revision=revision+1 WHERE id=?",
                (stamp(now()), stamp(now()), document_id),
            )
            audit(conn, user, row["org_id"], "document.trashed", document_id, {})
        return {"ok": True}

    @app.post("/api/documents/{document_id}/restore")
    def restore_document(document_id: str, data: Change, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = document(conn, document_id, user, manage=True, include_trash=True)
            check_revision(row, data.expected_revision)
            if not row["deleted_at"]:
                raise HTTPException(409, "이미 보관 중인 자료입니다.")
            conn.execute(
                "UPDATE documents SET deleted_at=NULL,updated_at=?,revision=revision+1 WHERE id=?",
                (stamp(now()), document_id),
            )
            audit(conn, user, row["org_id"], "document.restored", document_id, {})
        return {"ok": True}

    def mark_purged(conn, user, row):
        """Tombstone one trashed file and return its stored keys (removed after commit)."""
        instant = stamp(now())
        conn.execute(
            "UPDATE documents SET purged_at=?,updated_at=?,revision=revision+1 WHERE id=?",
            (instant, instant, row["id"]),
        )
        conn.execute("DELETE FROM document_favorites WHERE document_id=?", (row["id"],))
        keys = [
            r["storage_key"]
            for r in conn.execute(
                "SELECT DISTINCT storage_key FROM document_versions WHERE document_id=?", (row["id"],)
            )
        ]
        audit(conn, user, row["org_id"], "document.purged", row["id"], {"files": len(keys)})
        return keys

    def discard_unused(conn, keys):
        # Only after the decision is committed: a failed commit must not lose a file.
        for key in keys:
            if not conn.execute(
                """SELECT 1 FROM document_versions v JOIN documents d ON d.id=v.document_id
                   WHERE v.storage_key=? AND d.purged_at IS NULL LIMIT 1""",
                (key,),
            ).fetchone():
                store.discard(key)

    @app.post("/api/documents/trash/empty")
    def empty_trash(user=Depends(actor), conn=Depends(db)):
        """휴지통 비우기: every trashed file this person may manage is deleted for good, at once."""
        with transaction(conn):
            rows = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM documents WHERE deleted_at IS NOT NULL AND purged_at IS NULL"
                )
                if can_manage(conn, user, row, now())
            ]
            keys = [key for row in rows for key in mark_purged(conn, user, row)]
        discard_unused(conn, keys)
        return {"purged": len(rows)}

    @app.post("/api/documents/{document_id}/purge")
    def purge_document(document_id: str, data: Change, user=Depends(actor), conn=Depends(db)):
        """Delete a trashed file for good. Its stored contents are removed; a tombstone row stays
        so audit history, AI templates and other references keep a valid target, and it never
        shows up again anywhere, including the trash."""
        with transaction(conn):
            row = document(conn, document_id, user, manage=True, include_trash=True)
            check_revision(row, data.expected_revision)
            if not row["deleted_at"]:
                raise HTTPException(409, "휴지통에 있는 자료만 영구 삭제할 수 있습니다.")
            keys = mark_purged(conn, user, row)
        discard_unused(conn, keys)
        return {"ok": True}

    @app.post("/api/documents/{document_id}/restore-version")
    def restore_version(document_id: str, data: RestoreVersion, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = document(conn, document_id, user, manage=True)
            check_revision(row, data.expected_revision)
            old = version(conn, document_id, data.version)
            with store.verified(old):
                pass
            number = row["current_version"] + 1
            conn.execute(
                "INSERT INTO document_versions VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    document_id,
                    number,
                    old["storage_key"],
                    old["filename"],
                    old["size"],
                    old["checksum"],
                    user["id"],
                    stamp(now()),
                    f"v{data.version} 파일 복원",
                ),
            )
            conn.execute(
                "UPDATE documents SET current_version=?,revision=revision+1,updated_at=? WHERE id=?",
                (number, stamp(now()), document_id),
            )
            audit(
                conn,
                user,
                row["org_id"],
                "document.version-restored",
                document_id,
                {"source": data.version, "version": number},
            )
        return {"ok": True, "version": number}

    def check_readable_version(conn, document_id, number, user):
        row = document(conn, document_id, user)
        if row["current_version"] != number:
            raise HTTPException(404, "현재 파일의 미리보기만 열 수 있습니다.")

    @app.get("/api/documents/{document_id}/versions/{number}/preview")
    def preview(document_id: str, number: int, user=Depends(actor), conn=Depends(db)):
        check_readable_version(conn, document_id, number, user)
        saved = version(conn, document_id, number)
        with store.verified(saved) as path:
            result = file_preview(path, saved["filename"])
        check_readable_version(conn, document_id, number, user)
        if not result:
            return Response(status_code=204)
        content, media_type = result
        return Response(content, media_type=media_type)

    @app.get("/api/documents/{document_id}/versions/{number}/read")
    def reader(document_id: str, number: int, user=Depends(actor), conn=Depends(db)):
        check_readable_version(conn, document_id, number, user)
        saved = version(conn, document_id, number)
        with store.verified(saved) as path:
            try:
                pdf = print_preview.pdf(path, saved["filename"], saved["checksum"])
                result = read_content(path, saved["filename"], pdf)
            except READER_ERRORS:
                result = {"kind": "unavailable"}
        check_readable_version(conn, document_id, number, user)
        return result

    @app.get("/api/documents/{document_id}/versions/{number}/read/pages/{page}")
    def reader_page(document_id: str, number: int, page: int, user=Depends(actor), conn=Depends(db)):
        check_readable_version(conn, document_id, number, user)
        saved = version(conn, document_id, number)
        with store.verified(saved) as path:
            try:
                pdf = print_preview.pdf(path, saved["filename"], saved["checksum"]) if page > 0 else None
                image = read_page(path, saved["filename"], page, pdf) if page > 0 else None
            except READER_ERRORS:
                image = None
        check_readable_version(conn, document_id, number, user)
        if image is None:
            raise HTTPException(404, "표시할 페이지가 없습니다.")
        return Response(image, media_type="image/jpeg")

    @app.get("/api/documents/{document_id}/versions/{number}/download")
    def download(document_id: str, number: int, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = document(conn, document_id, user)
            saved = version(conn, document_id, number)
            link = store.download_url(saved)
            if link:
                audit(
                    conn,
                    user,
                    row["org_id"],
                    "document.download-authorized",
                    document_id,
                    {"version": number, "direct": True},
                )
                return RedirectResponse(link, status_code=303, headers={"Cache-Control": "no-store"})
            response = store.response(
                saved,
                media_type="application/octet-stream",
                filename=saved["filename"],
                content_disposition_type="attachment",
                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            )
            audit(conn, user, row["org_id"], "document.download-authorized", document_id, {"version": number})
        return response
