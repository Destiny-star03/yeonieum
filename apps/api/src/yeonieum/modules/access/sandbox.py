"""Invitation-only registration and application administration for the AWS sandbox."""

import hashlib
import secrets
from collections import deque
from contextlib import contextmanager
from datetime import timedelta
from threading import BoundedSemaphore, Lock
from time import monotonic
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from pwdlib import PasswordHash
from pydantic import Field, field_validator

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.modules.access.schemas import NewUser, StrictModel


class AuthenticationLimits:
    def __init__(self):
        self.concurrent = BoundedSemaphore(2)
        self.lock = Lock()
        self.attempts = deque()

    @contextmanager
    def password_work(self):
        if not self.concurrent.acquire(blocking=False):
            raise HTTPException(429, "잠시 후 다시 시도해 주세요.")
        try:
            yield
        finally:
            self.concurrent.release()

    def check_login(self, account_id):
        instant = monotonic()
        with self.lock:
            while self.attempts and self.attempts[0][0] <= instant - 300:
                self.attempts.popleft()
            if len(self.attempts) >= 150 or (
                account_id and sum(ident == account_id for _, ident in self.attempts) >= 12
            ):
                raise HTTPException(429, "로그인 요청이 많습니다. 잠시 후 다시 시도해 주세요.")
            self.attempts.append((instant, account_id))


class Credentials(StrictModel):
    name: str = Field(min_length=1, max_length=60)
    identifier: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{2,39}$")
    password: str = Field(min_length=12, max_length=128)

    @field_validator("name", "identifier", mode="before")
    @classmethod
    def strip_input(cls, value, info):
        if not isinstance(value, str):
            return value
        value = value.strip()
        return value.lower() if info.field_name == "identifier" else value

    @field_validator("password")
    @classmethod
    def password_rules(cls, value):
        return NewUser.password_rules(value)


class Registration(Credentials):
    code: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")


class TeacherAccess(StrictModel):
    enabled: bool = Field(strict=True)


class Memberships(StrictModel):
    unit_ids: list[str] = Field(min_length=1, max_length=20)


def token_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def sandbox_role(conn, user_id):
    row = conn.execute("SELECT purpose,approved FROM sandbox_accounts WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return None
    return row["purpose"] if row["approved"] else "pending"


def create_account(conn, data, password_hash, purpose, *, approved=False):
    if conn.execute("SELECT 1 FROM users WHERE identifier=?", (data.identifier,)).fetchone():
        raise HTTPException(409, "이미 사용 중인 아이디입니다.")
    ident = str(uuid4())
    # The shared schema requires a unique email value. These accounts are verified by invite code.
    conn.execute(
        "INSERT INTO users (id,name,email,identifier,phone,password_hash,email_verified) VALUES (?,?,?,?,?,?,1)",
        (ident, data.name, f"{ident}@accounts.invalid", data.identifier, "", password_hash),
    )
    conn.execute("INSERT INTO sandbox_accounts VALUES (?,?,?)", (ident, purpose, int(approved)))
    return ident


def create_admin(conn, data):
    hashed = PasswordHash.recommended().hash(data.password)
    with transaction(conn):
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise HTTPException(409, "빈 샌드박스 DB에서만 최초 ADMIN을 만들 수 있습니다.")
        ident = create_account(conn, data, hashed, "root", approved=True)
        audit(conn, {"id": ident}, "sandbox", "sandbox.admin-created", ident, {})
    return ident


def install_sandbox_routes(app, db, session_actor, now, limits):
    def manager(request, conn):
        user = session_actor(request, conn)
        if user["sandbox_role"] not in {"root", "teacher"}:
            raise HTTPException(403, "가입 관리 권한이 필요합니다.")
        return user, "teacher" if user["sandbox_role"] == "root" else "member"

    @app.get("/api/auth/signup/manage")
    def manage(request: Request, conn=Depends(db)):
        _, purpose = manager(request, conn)
        accounts = conn.execute(
            "SELECT u.id,u.name,u.identifier,s.approved FROM sandbox_accounts s JOIN users u ON s.user_id=u.id "
            "WHERE s.purpose=? AND u.active=1 ORDER BY s.approved,u.name,u.identifier",
            (purpose,),
        ).fetchall()
        return {"purpose": purpose, "accounts": [dict(row) for row in accounts]}

    @app.post("/api/auth/signup/codes", status_code=201)
    def create_code(request: Request, conn=Depends(db)):
        token = secrets.token_urlsafe(32)
        ident = str(uuid4())
        expires_at = stamp(now() + timedelta(hours=24))
        with transaction(conn):
            user, purpose = manager(request, conn)
            conn.execute(
                "INSERT INTO sandbox_signup_codes VALUES (?,?,?,?,?,NULL,NULL)",
                (ident, token_hash(token), purpose, user["id"], expires_at),
            )
            audit(conn, user, "sandbox", "sandbox.code-issued", ident, {"purpose": purpose})
        return {"code": token, "expires_at": expires_at}

    @app.post("/api/auth/signup", status_code=201)
    def signup(data: Registration, conn=Depends(db)):
        digest = token_hash(data.code)

        def current_invite():
            return conn.execute(
                "SELECT * FROM sandbox_signup_codes WHERE token_hash=? AND expires_at>? "
                "AND used_at IS NULL AND revoked_at IS NULL",
                (digest, stamp(now())),
            ).fetchone()

        if not current_invite():
            raise HTTPException(400, "초대 코드가 없거나 만료되었습니다.")
        with limits.password_work():
            hashed = PasswordHash.recommended().hash(data.password)
        with transaction(conn):
            invite = current_invite()
            if not invite:
                raise HTTPException(400, "초대 코드가 없거나 만료되었습니다.")
            ident = create_account(conn, data, hashed, invite["purpose"])
            conn.execute("UPDATE sandbox_signup_codes SET used_at=? WHERE id=?", (stamp(now()), invite["id"]))
            audit(conn, {"id": ident}, "sandbox", "sandbox.account-registered", ident, {})
        return {"ok": True}

    @app.post("/api/auth/signup/{user_id}/teacher")
    def teacher(user_id: str, data: TeacherAccess, request: Request, conn=Depends(db)):
        with transaction(conn):
            user, purpose = manager(request, conn)
            if purpose != "teacher":
                raise HTTPException(403, "ADMIN만 선생님 권한을 변경할 수 있습니다.")
            target = conn.execute(
                "SELECT 1 FROM sandbox_accounts s JOIN users u ON u.id=s.user_id "
                "WHERE s.user_id=? AND s.purpose='teacher' AND u.active=1",
                (user_id,),
            ).fetchone()
            if not target:
                raise HTTPException(404, "선생님 가입 계정을 찾을 수 없습니다.")
            conn.execute(
                "UPDATE sandbox_accounts SET approved=? WHERE user_id=?", (int(data.enabled), user_id)
            )
            conn.execute("UPDATE users SET is_admin=? WHERE id=?", (int(data.enabled), user_id))
            if not data.enabled:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                conn.execute(
                    "UPDATE sandbox_signup_codes SET revoked_at=? WHERE created_by=? AND used_at IS NULL",
                    (stamp(now()), user_id),
                )
            audit(conn, user, "sandbox", "sandbox.teacher-access", user_id, {"enabled": data.enabled})
        return {"ok": True}

    @app.post("/api/auth/signup/{user_id}/memberships")
    def approve_member(user_id: str, data: Memberships, request: Request, conn=Depends(db)):
        with transaction(conn):
            user, purpose = manager(request, conn)
            if purpose != "member":
                raise HTTPException(403, "담당 선생님만 가입자의 소속을 승인할 수 있습니다.")
            target = conn.execute(
                "SELECT s.approved FROM sandbox_accounts s JOIN users u ON u.id=s.user_id "
                "WHERE s.user_id=? AND s.purpose='member' AND u.active=1",
                (user_id,),
            ).fetchone()
            if not target or target["approved"]:
                raise HTTPException(409, "승인을 기다리는 계정을 선택해 주세요.")
            units = list(dict.fromkeys(data.unit_ids))
            for ident in units:
                entry = conn.execute(
                    "SELECT u.org_id FROM units u JOIN units o ON o.id=u.org_id "
                    "WHERE u.id=? AND u.active=1 AND o.active=1",
                    (ident,),
                ).fetchone()
                if not entry:
                    raise HTTPException(422, "현재 사용 중인 소속을 선택해 주세요.")
                conn.execute("INSERT INTO memberships VALUES (?,?)", (user_id, ident))
                audit(conn, user, entry["org_id"], "sandbox.membership-approved", user_id, {"unit_id": ident})
            conn.execute("UPDATE sandbox_accounts SET approved=1 WHERE user_id=?", (user_id,))
        return {"ok": True}
