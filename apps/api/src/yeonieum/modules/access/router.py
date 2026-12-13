"""Access feature HTTP handlers; all mutations recheck scope inside a transaction."""

import hashlib
import json
import secrets
from datetime import timedelta
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, Response
from pwdlib import PasswordHash

from yeonieum.core.database import audit, connect, stamp, transaction
from yeonieum.core.postgres import PostgresDatabase
from yeonieum.modules.access.audiences import sharing_groups
from yeonieum.modules.access.catalog import ROLE_LABELS, SCOPE_LABELS, allowed_scope_kinds
from yeonieum.modules.access.invitations import install_invitation_routes, issue_invitation
from yeonieum.modules.access.policy import (
    active_roles,
    can_create_child_unit,
    can_grant,
    can_register,
    can_remove_child_unit,
    deny,
    descendants,
    effective,
    role_label_for_unit,
    scope,
    unit,
    validate_role_unit,
)
from yeonieum.modules.access.role_routes import install_role_routes
from yeonieum.modules.access.sandbox import AuthenticationLimits, install_sandbox_routes, sandbox_role
from yeonieum.modules.access.schemas import Grant, Login, NewUser, RemoveUser, Revoke
from yeonieum.modules.organizations.router import install_organization_routes


def install_routes(app, database, now, *, sandbox=False, mailer=None, mail_reason=""):
    password_hash = PasswordHash.recommended()
    fallback_hash = password_hash.hash(secrets.token_urlsafe(32))
    limits = AuthenticationLimits() if sandbox else None

    def db():
        conn = connect(database)
        try:
            yield conn
        finally:
            conn.close()

    def session_actor(request: Request, conn=Depends(db)):
        token = request.cookies.get("yeonieum_session", "")
        row = conn.execute(
            "SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1 AND u.email_verified=1",
            (hashlib.sha256(token.encode()).hexdigest(), stamp(now())),
        ).fetchone()
        if not row:
            raise HTTPException(401, "로그인이 필요합니다.")
        user = dict(row)
        if sandbox:
            user["sandbox_role"] = sandbox_role(conn, user["id"])
            if not user["sandbox_role"]:
                raise HTTPException(401, "로그인이 필요합니다.")
        return user

    def actor(request: Request, conn=Depends(db)):
        user = session_actor(request, conn)
        if sandbox and user["sandbox_role"] not in {"teacher", "member"}:
            deny("활성 업무 권한이 필요합니다.")
        return user

    def safe_user(row):
        user = {
            key: row[key]
            for key in ["id", "name", "email", "identifier", "phone", "is_admin", "email_verified"]
        }
        if sandbox:
            user.update(email="", sandbox_role=dict(row).get("sandbox_role"))
        return user

    @app.get("/api/health")
    def health():
        mode = "sandbox" if sandbox else "local-demo"
        if isinstance(database, PostgresDatabase):
            with database.connect() as conn:
                conn.execute("SELECT 1")
            return {"status": "ok", "mode": mode, "database": "postgresql"}
        return {"status": "ok", "mode": mode}

    @app.post("/api/auth/login")
    def login(data: Login, response: Response, conn=Depends(db)):
        row = conn.execute(
            "SELECT * FROM users WHERE identifier=? AND active=1",
            (data.identifier.strip().lower() if sandbox else data.identifier,),
        ).fetchone()
        stored_hash = row["password_hash"] if row else fallback_hash
        if limits:
            limits.check_login(row["id"] if row else None)
            with limits.password_work():
                valid = password_hash.verify(data.password, stored_hash)
        else:
            valid = password_hash.verify(data.password, stored_hash)
        if not row or not valid or not row["email_verified"]:
            raise HTTPException(401, "계정 또는 비밀번호를 확인해 주세요.")
        user = dict(row)
        token = secrets.token_urlsafe(32)
        with transaction(conn):
            if sandbox:
                user["sandbox_role"] = sandbox_role(conn, user["id"])
                current = conn.execute("SELECT active FROM users WHERE id=?", (user["id"],)).fetchone()
                if not user["sandbox_role"] or not current or not current["active"]:
                    raise HTTPException(401, "계정 또는 비밀번호를 확인해 주세요.")
            conn.execute("DELETE FROM sessions WHERE expires_at<=?", (stamp(now()),))
            conn.execute(
                "INSERT INTO sessions VALUES (?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), row["id"], stamp(now() + timedelta(hours=2))),
            )
        response.set_cookie(
            "yeonieum_session",
            token,
            httponly=True,
            samesite="strict",
            secure=sandbox,
            path="/api",
            max_age=7200,
        )
        return safe_user(user)

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response, conn=Depends(db)):
        token = request.cookies.get("yeonieum_session", "")
        with transaction(conn):
            conn.execute(
                "DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)
            )
        response.delete_cookie(
            "yeonieum_session", path="/api", secure=sandbox, httponly=True, samesite="strict"
        )
        return {"ok": True}

    @app.get("/api/me")
    def me(user=Depends(session_actor), conn=Depends(db)):
        return {**safe_user(user), "assignments": active_roles(conn, user, now())}

    @app.get("/api/workspace")
    def workspace(user=Depends(actor), conn=Depends(db)):
        allowed = scope(conn, user, now())
        # Include ancestor labels for navigation, without widening the permission scope.
        visible = set(allowed)
        for ident in list(allowed):
            parent = unit(conn, ident)["parent_id"]
            while parent:
                visible.add(parent)
                parent = unit(conn, parent)["parent_id"]
        units = [
            {**dict(r), "in_scope": r["id"] in allowed}
            for r in conn.execute("SELECT * FROM units")
            if r["id"] in visible or user["is_admin"]
        ]
        roles = []
        people = []
        contact_scope = set()
        if user["is_admin"]:
            contact_scope = allowed
        for r in active_roles(conn, user, now()):
            if r["role"] in {"head", "chair", "department_head"}:
                contact_scope.update(descendants(conn, r["unit_id"]))
        for r in conn.execute("SELECT * FROM assignments"):
            if user["is_admin"] or r["unit_id"] in allowed or r["user_id"] == user["id"]:
                roles.append(
                    {
                        **dict(r),
                        "effective": effective(conn, r, now()),
                        "role_label": role_label_for_unit(conn, unit(conn, r["unit_id"]), r["role"]),
                    }
                )
        for r in conn.execute("SELECT * FROM users WHERE active=1"):
            homes = {
                m[0] for m in conn.execute("SELECT unit_id FROM memberships WHERE user_id=?", (r["id"],))
            }
            if r["id"] == user["id"] or user["is_admin"] or homes & allowed:
                person = {
                    "id": r["id"],
                    "name": r["name"],
                    "unit_ids": sorted(
                        homes if user["is_admin"] or r["id"] == user["id"] else homes & allowed
                    ),
                }
                if r["id"] == user["id"] or user["is_admin"] or homes & contact_scope:
                    person.update(safe_user(r))
                people.append(person)
        contacts = []
        for r in conn.execute("SELECT * FROM assignments WHERE role IN ('head','chair')"):
            if effective(conn, r, now()):
                person = conn.execute(
                    "SELECT id,name,email,phone FROM users WHERE id=?", (r["user_id"],)
                ).fetchone()
                contacts.append(
                    {
                        **({**dict(person), "email": ""} if sandbox else dict(person)),
                        "org_id": unit(conn, r["unit_id"])["org_id"],
                        "org_name": unit(conn, unit(conn, r["unit_id"])["org_id"])["name"],
                    }
                )
        definitions = [
            dict(r)
            for r in conn.execute("SELECT * FROM role_definitions")
            if user["is_admin"] or any(u["org_id"] == r["org_id"] for u in units)
        ]
        options = [
            {"unit_id": u["id"], "role": r["code"], "label": role_label_for_unit(conn, dict(u), r["code"])}
            for u in conn.execute("SELECT * FROM units")
            for r in definitions
            if r["org_id"] == u["org_id"]
            if can_grant(conn, user, dict(u), r["code"], now())
        ]
        return {
            "units": units,
            "users": people,
            "assignments": roles,
            "contacts": contacts,
            "grant_options": options,
            "roles": {**ROLE_LABELS, **{r["code"]: r["label"] for r in definitions if not r["builtin"]}},
            "role_definitions": definitions,
            "can_manage_role_types": bool(user["is_admin"]),
            "unit_creation_options": [
                {
                    "parent_id": u["id"],
                    "org_id": u["org_id"],
                    "kind": {
                        "organization": "department"
                        if u["org_id"] == "council"
                        else "club"
                        if u["org_id"] == "clubs"
                        else "office",
                        "department": "year",
                        "year": "class",
                    }[u["kind"]],
                }
                for u in units
                if can_create_child_unit(conn, user, u, now())
            ],
            "unit_deletion_options": [u["id"] for u in units if can_remove_child_unit(conn, user, u, now())],
            "sharing_groups": sharing_groups(conn, user, now()),
            "scope_kinds": SCOPE_LABELS,
            "role_scope_kinds": {
                u["id"]: sorted(allowed_scope_kinds(u["id"])) for u in units if u["kind"] == "organization"
            },
            "server_time": stamp(now()),
        }

    @app.post("/api/users", status_code=201)
    def create_user(data: NewUser, response: Response, user=Depends(actor), conn=Depends(db)):
        if sandbox:
            raise HTTPException(404, "초대 코드로 가입해 주세요.")
        with transaction(conn):
            targets = [unit(conn, ident) for ident in data.unit_ids]
            if not all(can_register(conn, user, target, now()) for target in targets):
                deny()
            matches = conn.execute(
                "SELECT * FROM users WHERE identifier=? OR lower(email)=?", (data.identifier, data.email)
            ).fetchall()
            restored = False
            if matches:
                existing = matches[0]
                if (
                    len(matches) != 1
                    or existing["active"]
                    or existing["identifier"] != data.identifier
                    or existing["email"].lower() != data.email
                ):
                    raise HTTPException(
                        409, "이미 사용 중이거나 기존 계정 정보와 일치하지 않는 학번·이메일입니다."
                    )
                if not user["is_admin"] or existing["is_admin"]:
                    deny("삭제 계정 복구는 담당 선생님만 할 수 있습니다.")
                ident = existing["id"]
                conn.execute(
                    "UPDATE users SET name=?,email=?,phone=?,password_hash=?,active=1,email_verified=0 WHERE id=?",
                    (
                        data.name,
                        data.email,
                        data.phone,
                        PasswordHash.recommended().hash(data.password),
                        ident,
                    ),
                )
                conn.execute("DELETE FROM sessions WHERE user_id=?", (ident,))
                conn.execute(
                    "UPDATE assignments SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                    (stamp(now()), ident),
                )
                conn.execute("DELETE FROM memberships WHERE user_id=?", (ident,))
                restored = True
                response.status_code = 200
            else:
                ident = str(uuid4())
                conn.execute(
                    "INSERT INTO users (id,name,email,identifier,phone,password_hash,is_admin,active,email_verified) VALUES (?,?,?,?,?,?,0,1,0)",
                    (
                        ident,
                        data.name,
                        data.email,
                        data.identifier,
                        data.phone,
                        PasswordHash.recommended().hash(data.password),
                    ),
                )
            for target in targets:
                conn.execute("INSERT INTO memberships VALUES (?,?)", (ident, target["id"]))
            for org in {t["org_id"] for t in targets}:
                audit(
                    conn,
                    user,
                    org,
                    "user.restored" if restored else "user.registered",
                    ident,
                    {"unit_ids": [t["id"] for t in targets if t["org_id"] == org]},
                )
            issue_invitation(conn, user, ident, now())
        return {"id": ident, "name": data.name, "restored": restored, "delivery": "local-preview"}

    @app.post("/api/users/{user_id}/remove")
    def remove_user(user_id: str, data: RemoveUser, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            if not user["is_admin"]:
                deny("담당 선생님만 담당자를 제거할 수 있습니다.")
            target = conn.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
            if not target:
                raise HTTPException(404, "담당자를 찾을 수 없습니다.")
            if target["is_admin"] or user_id == user["id"]:
                deny("관리자 계정은 담당자 제거 대상이 아닙니다.")
            conn.execute("UPDATE users SET active=0 WHERE id=?", (user_id,))
            conn.execute(
                "UPDATE invitations SET revoked_at=? WHERE user_id=? AND used_at IS NULL AND revoked_at IS NULL",
                (stamp(now()), user_id),
            )
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            for row in conn.execute(
                "SELECT * FROM assignments WHERE user_id=? AND revoked_at IS NULL", (user_id,)
            ).fetchall():
                conn.execute("UPDATE assignments SET revoked_at=? WHERE id=?", (stamp(now()), row["id"]))
                audit(
                    conn,
                    user,
                    unit(conn, row["unit_id"])["org_id"],
                    "role.revoked",
                    row["id"],
                    {"reason": "담당자 제거"},
                )
            orgs = {
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT u.org_id FROM memberships m JOIN units u ON u.id=m.unit_id WHERE m.user_id=?",
                    (user_id,),
                )
            }
            for org in orgs:
                audit(conn, user, org, "user.removed", user_id, {})
        return {"ok": True}

    @app.post("/api/assignments", status_code=201)
    def grant(data: Grant, user=Depends(actor), conn=Depends(db)):
        if data.starts_at.tzinfo is None or data.ends_at.tzinfo is None:
            raise HTTPException(422, "시간대를 포함해 주세요.")
        start, stop = stamp(data.starts_at), stamp(data.ends_at)
        if start >= stop:
            raise HTTPException(422, "종료는 시작 이후여야 합니다.")
        with transaction(conn):
            target = unit(conn, data.unit_id)
            validate_role_unit(conn, target, data.role)
            if data.user_id == user["id"]:
                deny("본인 역할을 스스로 변경할 수 없습니다.")
            if not can_grant(conn, user, target, data.role, now()):
                deny()
            recipient = conn.execute(
                "SELECT * FROM users WHERE id=? AND active=1", (data.user_id,)
            ).fetchone()
            if not recipient or recipient["is_admin"]:
                deny("유효한 학생 계정이 필요합니다.")
            homes = {
                r[0] for r in conn.execute("SELECT unit_id FROM memberships WHERE user_id=?", (data.user_id,))
            }
            # Authorized organization leaders can explicitly add another scoped
            # affiliation in their own organization while granting a role. Lower
            # officers still need an existing matching affiliation.
            route_affiliation = any(unit(conn, home)["org_id"] == target["org_id"] for home in homes) and (
                user["is_admin"]
                or any(
                    r["role"] in {"chair", "head"} and unit(conn, r["unit_id"])["org_id"] == target["org_id"]
                    for r in active_roles(conn, user, now())
                )
            )
            if not homes & descendants(conn, target["id"]) and not route_affiliation:
                raise HTTPException(422, "대상 계정의 소속과 역할 범위가 일치하지 않습니다.")
            parent = None
            if data.role == "chair":
                parent = conn.execute(
                    "SELECT * FROM assignments WHERE id=?", (data.prerequisite_id,)
                ).fetchone()
                if (
                    not parent
                    or parent["role"] != "department_head"
                    or parent["user_id"] != data.user_id
                    or not effective(conn, parent, now())
                ):
                    raise HTTPException(422, "현재 유효한 본인의 학회장 자격을 연결해 주세요.")
                if parent["starts_at"] != start or parent["ends_at"] != stop:
                    raise HTTPException(422, "의장·학회장의 공식 임기는 같아야 합니다.")
                if not data.election_note.strip():
                    raise HTTPException(422, "학회장 투표에 따른 선출 확인 내용을 입력해 주세요.")
            elif data.prerequisite_id or data.election_note:
                raise HTTPException(422, "의장에만 선출·전제 자격을 연결합니다.")
            rows = conn.execute(
                "SELECT * FROM assignments WHERE unit_id=? AND role=? AND revoked_at IS NULL",
                (data.unit_id, data.role),
            )
            for row in rows:
                if (
                    row["starts_at"] < stop
                    and start < row["ends_at"]
                    and (
                        row["user_id"] == data.user_id
                        or data.role in {"head", "chair", "department_head", "class_rep", "club_head"}
                    )
                ):
                    raise HTTPException(409, "같은 범위·기간에 중복된 역할이 있습니다.")
            ident = str(uuid4())
            conn.execute(
                "INSERT INTO assignments VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    data.user_id,
                    data.unit_id,
                    data.role,
                    start,
                    stop,
                    stamp(now()),
                    user["id"],
                    None,
                    data.prerequisite_id,
                    data.election_note,
                ),
            )
            if route_affiliation and target["id"] != target["org_id"]:
                conn.execute(
                    "INSERT INTO memberships VALUES (?,?) ON CONFLICT DO NOTHING",
                    (data.user_id, target["id"]),
                )
                conn.execute(
                    "DELETE FROM memberships WHERE user_id=? AND unit_id=?", (data.user_id, target["org_id"])
                )
            audit(
                conn,
                user,
                target["org_id"],
                "role.granted",
                ident,
                {"user_id": data.user_id, "role": data.role, "unit_id": data.unit_id},
            )
        return {"id": ident}

    @app.post("/api/assignments/{assignment_id}/revoke")
    def revoke(assignment_id: str, data: Revoke, user=Depends(actor), conn=Depends(db)):
        with transaction(conn):
            row = conn.execute("SELECT * FROM assignments WHERE id=?", (assignment_id,)).fetchone()
            if not row:
                raise HTTPException(404, "역할을 찾을 수 없습니다.")
            target = unit(conn, row["unit_id"])
            if row["user_id"] == user["id"]:
                deny("본인 역할 변경은 담당 선생님에게 요청해 주세요.")
            if not user["is_admin"] and not can_grant(conn, user, target, row["role"], now()):
                deny()
            if row["revoked_at"]:
                raise HTTPException(409, "이미 회수된 역할입니다.")
            conn.execute("UPDATE assignments SET revoked_at=? WHERE id=?", (stamp(now()), assignment_id))
            audit(conn, user, target["org_id"], "role.revoked", assignment_id, {"reason": data.reason})
            for dependent in conn.execute(
                "SELECT id FROM assignments WHERE prerequisite_id=? AND revoked_at IS NULL", (assignment_id,)
            ).fetchall():
                conn.execute(
                    "UPDATE assignments SET revoked_at=? WHERE id=?", (stamp(now()), dependent["id"])
                )
                audit(
                    conn,
                    user,
                    target["org_id"],
                    "role.dependency-ended",
                    dependent["id"],
                    {"prerequisite_id": assignment_id},
                )
        return {"ok": True}

    @app.get("/api/audit")
    def activity(user=Depends(actor), conn=Depends(db)):
        orgs = set()
        if user["is_admin"]:
            orgs = {r["id"] for r in conn.execute("SELECT id FROM units WHERE kind='organization'")}
        else:
            orgs = {
                unit(conn, r["unit_id"])["org_id"]
                for r in active_roles(conn, user, now())
                if r["role"] in {"head", "chair"}
            }
        if not orgs:
            deny("최고 책임자 또는 선생님만 감사 이력을 조회합니다.")
        return [
            {**dict(r), "detail": json.loads(r["detail"])}
            for r in conn.execute("SELECT * FROM audit ORDER BY at DESC LIMIT 1000")
            if r["org_id"] in orgs
        ][:100]

    install_organization_routes(app, db, actor, now)
    if sandbox:
        install_sandbox_routes(app, db, session_actor, now, limits, mailer, mail_reason)
    else:
        install_invitation_routes(app, db, actor, now)
    install_role_routes(app, db, actor, now)
    return db, actor
