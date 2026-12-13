"""Year/organization folders; personal containers never grant access to managers."""

from uuid import uuid4

from fastapi import Depends, HTTPException, Query

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.modules.access.policy import unit
from yeonieum.modules.documents.policy import can_manage, manager, organization_access, private_folder_access
from yeonieum.modules.documents.schemas import Folder, FolderColor, FolderEverywhere


def can_view_folder(conn, row, user, now):
    if row["audience"] == "private":
        return row["created_by"] == user["id"] and private_folder_access(conn, user, row["org_id"], now)
    return organization_access(conn, user, row["org_id"], now)


def can_remove_folder(conn, row, user, now):
    return row["created_by"] == user["id"] or (
        row["audience"] == "organization" and manager(conn, user, {"unit_id": row["org_id"]}, now)
    )


def folder_for(conn, ident, user, now):
    row = conn.execute("SELECT * FROM document_folders WHERE id=?", (ident,)).fetchone()
    if not row or not can_view_folder(conn, row, user, now):
        raise HTTPException(404, "폴더가 없거나 현재 접근할 수 없습니다.")
    return row


def validate_folder(conn, folder_id, user, now, *, org_id, academic_year, audience):
    if folder_id is None:
        return
    folder = folder_for(conn, folder_id, user, now)
    if folder["org_id"] != org_id or folder["academic_year"] != academic_year:
        raise HTTPException(422, "폴더와 파일의 연도·단체가 같아야 합니다.")
    # A shared folder holds any shared file, including narrower group shares (each file keeps
    # its own readers); a private folder holds only private files, and the reverse.
    if (folder["audience"] == "private") != (audience == "private"):
        raise HTTPException(
            422, "개인 보관 파일은 개인 폴더에만, 공유 파일은 단체 공유 폴더에만 넣을 수 있습니다."
        )


def insert_folder(conn, user, data: Folder, instant):
    access = private_folder_access if data.audience == "private" else organization_access
    if not access(conn, user, data.org_id, instant):
        raise HTTPException(403, "현재 담당하는 단체에만 폴더를 만들 수 있습니다.")
    if data.parent_id:
        parent = folder_for(conn, data.parent_id, user, instant)
        if any(parent[k] != getattr(data, k) for k in ("org_id", "academic_year", "audience")):
            raise HTTPException(422, "상위 폴더의 연도·단체·공유 방식을 유지해 주세요.")
    duplicate = conn.execute(
        "SELECT * FROM document_folders WHERE org_id=? AND academic_year=? AND parent_id IS NOT DISTINCT FROM ? AND audience=? AND lower(name)=lower(?)",
        (data.org_id, data.academic_year, data.parent_id, data.audience, data.name),
    ).fetchall()
    if any(data.audience != "private" or row["created_by"] == user["id"] for row in duplicate):
        name = unit(conn, data.org_id)["name"]
        raise HTTPException(409, f"{name}에 같은 위치·같은 이름의 폴더가 있습니다.")
    ident = uuid4().hex
    conn.execute(
        """INSERT INTO document_folders
           (id,org_id,academic_year,parent_id,name,audience,created_by,created_at,color)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            ident,
            data.org_id,
            data.academic_year,
            data.parent_id,
            data.name,
            data.audience,
            user["id"],
            stamp(instant),
            data.color,
        ),
    )
    detail = data.model_dump(exclude={"name"} if data.audience == "private" else set())
    audit(conn, user, data.org_id, "document.folder-created", ident, detail)
    return ident


def find_or_create_shared_folder(conn, user, *, org_id, academic_year, name, color, instant):
    """The top-level shared folder of this name in one organization, made if missing."""
    row = conn.execute(
        """SELECT * FROM document_folders WHERE org_id=? AND academic_year=? AND parent_id IS NULL
           AND audience='organization' AND lower(name)=lower(?) ORDER BY created_at,id LIMIT 1""",
        (org_id, academic_year, name),
    ).fetchone()
    if row:
        return row["id"]
    data = Folder(org_id=org_id, academic_year=academic_year, name=name, audience="organization", color=color)
    return insert_folder(conn, user, data, instant)


def install_folder_routes(app, db, actor, now):
    @app.get("/api/documents/folders")
    def listing(
        academic_year: int = Query(ge=1900, le=2200),
        org_id: str = Query(default="", max_length=100),
        audience: str = Query(default="all", pattern="^(all|private|organization)$"),
        user=Depends(actor),
        conn=Depends(db),
    ):
        return [
            {**dict(row), "can_remove": can_remove_folder(conn, row, user, now())}
            for row in conn.execute(
                """SELECT * FROM document_folders WHERE academic_year=? AND (?='' OR org_id=?)
                   AND (?='all' OR audience=?) ORDER BY name,id""",
                (academic_year, org_id, org_id, audience, audience),
            )
            if can_view_folder(conn, row, user, now())
        ]

    @app.post("/api/documents/folders", status_code=201)
    def create(data: Folder, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            return {"id": insert_folder(conn, user, data, now())}

    @app.post("/api/documents/folders/all", status_code=201)
    def create_everywhere(data: FolderEverywhere, user=Depends(actor), conn=Depends(db)):
        """'전체': the same folder in every organization in operation that the user may use.
        All or nothing, so a name clash in one organization creates none."""
        with transaction(conn):
            access = private_folder_access if data.audience == "private" else organization_access
            targets = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM units WHERE kind='organization' AND active=1 ORDER BY name,id"
                )
                if access(conn, user, row["id"], now())
            ]
            if not targets:
                raise HTTPException(403, "폴더를 만들 수 있는 단체가 없습니다.")
            created = [
                {
                    "id": insert_folder(conn, user, Folder(**data.model_dump(), org_id=org_id), now()),
                    "org_id": org_id,
                }
                for org_id in targets
            ]
        return {"folders": created}

    @app.post("/api/documents/folders/{ident}/color")
    def recolor(ident: str, data: FolderColor, user=Depends(actor), conn=Depends(db)):
        """Whoever may remove a folder may also repaint it; nothing else about it changes."""
        with transaction(conn):
            instant = now()
            folder = folder_for(conn, ident, user, instant)
            if not can_remove_folder(conn, folder, user, instant):
                raise HTTPException(403, "이 폴더의 색을 바꿀 권한이 없습니다.")
            if folder["color"] != data.color:
                conn.execute("UPDATE document_folders SET color=? WHERE id=?", (data.color, ident))
                audit(
                    conn,
                    user,
                    folder["org_id"],
                    "document.folder-recolored",
                    ident,
                    {"before": folder["color"], "after": data.color},
                )
        return {"id": ident, "color": data.color}

    @app.post("/api/documents/folders/{ident}/remove")
    def remove(ident: str, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            instant = now()
            folder = folder_for(conn, ident, user, instant)
            if not can_remove_folder(conn, folder, user, instant):
                raise HTTPException(403, "이 폴더를 삭제할 권한이 없습니다.")
            if folder["audience"] == "organization" and not manager(
                conn, user, {"unit_id": folder["org_id"]}, instant
            ):
                if conn.execute(
                    "SELECT 1 FROM document_folders WHERE parent_id=? AND created_by!=? LIMIT 1",
                    (ident, user["id"]),
                ).fetchone() or any(
                    not can_manage(conn, user, doc, instant)
                    for doc in conn.execute("SELECT * FROM documents WHERE folder_id=?", (ident,))
                ):
                    raise HTTPException(403, "이동 권한이 없는 자료나 하위 폴더가 들어 있습니다.")
            parent_id = folder["parent_id"]
            conflict = conn.execute(
                """SELECT 1 FROM document_folders child
                   JOIN document_folders sibling ON lower(sibling.name)=lower(child.name)
                     AND sibling.org_id=child.org_id AND sibling.academic_year=child.academic_year
                     AND sibling.audience=child.audience
                     AND (child.audience!='private' OR sibling.created_by=child.created_by)
                   WHERE child.parent_id=? AND sibling.parent_id IS NOT DISTINCT FROM ?
                     AND sibling.id!=? LIMIT 1""",
                (ident, parent_id, ident),
            ).fetchone()
            if conflict:
                raise HTTPException(409, "상위 위치에 이름이 같은 폴더가 있어 삭제할 수 없습니다.")
            folders = conn.execute(
                "UPDATE document_folders SET parent_id=? WHERE parent_id=?", (parent_id, ident)
            ).rowcount
            documents = conn.execute(
                "UPDATE documents SET folder_id=?, revision=revision+1, updated_at=? WHERE folder_id=?",
                (parent_id, stamp(instant), ident),
            ).rowcount
            conn.execute("DELETE FROM document_folders WHERE id=?", (ident,))
            audit(
                conn,
                user,
                folder["org_id"],
                "document.folder-removed",
                ident,
                {"parent_id": parent_id, "folders": folders, "documents": documents},
            )
        return {"parent_id": parent_id}
