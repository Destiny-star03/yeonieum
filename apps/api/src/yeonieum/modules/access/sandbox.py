"""Registration and application administration for the AWS sandbox.

Teachers join with an invitation code from the administrator. Students join with their school
mail (C-45): a six-digit code sent to an @yc.ac.kr address proves the inbox, and the account then
waits for a teacher's approval exactly like an invited one."""

import hashlib
import re
import secrets
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import BoundedSemaphore, Lock
from time import monotonic
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from pwdlib import PasswordHash
from pydantic import Field, field_validator

from yeonieum.core.database import audit, stamp, transaction
from yeonieum.core.mailer import MailUnavailable
from yeonieum.modules.access.schemas import NewUser, StrictModel

SCHOOL_DOMAIN = "yc.ac.kr"
SCHOOL_EMAIL = re.compile(r"^[a-z0-9][a-z0-9._%+-]{0,63}@yc\.ac\.kr$")
CODE_LIFETIME = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
CODES_PER_HOUR = 5
CODE_ATTEMPTS = 5


class AuthenticationLimits:
    def __init__(self):
        self.concurrent = BoundedSemaphore(2)
        self.lock = Lock()
        self.attempts = deque()
        self.mails = deque()

    def check_mail(self):
        """At most 30 verification mails per five minutes for the whole site, whoever asks."""
        instant = monotonic()
        with self.lock:
            while self.mails and self.mails[0] <= instant - 300:
                self.mails.popleft()
            if len(self.mails) >= 30:
                raise HTTPException(429, "인증 메일 요청이 많습니다. 잠시 후 다시 시도해 주세요.")
            self.mails.append(instant)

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


class SchoolEmail(StrictModel):
    email: str = Field(min_length=5, max_length=120)

    @field_validator("email", mode="before")
    @classmethod
    def lower(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def school_domain(cls, value):
        if not SCHOOL_EMAIL.fullmatch(value):
            raise ValueError("학교 메일(@yc.ac.kr)만 쓸 수 있습니다.")
        return value


class EmailRegistration(SchoolEmail):
    code: str = Field(pattern=r"^\d{6}$")
    name: str = Field(min_length=1, max_length=60)
    student_id: str = Field(pattern=r"^\d{8}$")
    password: str = Field(min_length=12, max_length=128)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("password")
    @classmethod
    def password_rules(cls, value):
        return NewUser.password_rules(value)


class TeacherAccess(StrictModel):
    enabled: bool = Field(strict=True)


class Memberships(StrictModel):
    unit_ids: list[str] = Field(min_length=1, max_length=20)


def token_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def code_hash(salt, code):
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


def verification_mail(code):
    return (
        "[연이음] 회원가입 인증번호",
        f"""연이음 회원가입 인증번호는 {code} 입니다.

가입 화면에 10분 안에 입력해 주세요. 가입을 마치면 담당 선생님이 소속을 확인한 뒤 승인합니다.
직접 요청하지 않았다면 이 메일은 무시하셔도 됩니다. 인증번호를 다른 사람에게 알려 주지 마세요.

연이음 · 연암공과대학교 학생자치기구 업무 포털
""",
    )


def sandbox_role(conn, user_id):
    row = conn.execute("SELECT purpose,approved FROM sandbox_accounts WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return None
    return row["purpose"] if row["approved"] else "pending"


def create_account(conn, data, password_hash, purpose, *, approved=False, email=None):
    if conn.execute("SELECT 1 FROM users WHERE identifier=?", (data.identifier,)).fetchone():
        raise HTTPException(409, "이미 사용 중인 아이디입니다.")
    if email and conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        raise HTTPException(409, "이미 가입된 학교 메일입니다.")
    ident = str(uuid4())
    # The shared schema requires a unique email value. Invited accounts have none of their own.
    conn.execute(
        "INSERT INTO users (id,name,email,identifier,phone,password_hash,email_verified) VALUES (?,?,?,?,?,?,1)",
        (ident, data.name, email or f"{ident}@accounts.invalid", data.identifier, "", password_hash),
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


def install_sandbox_routes(app, db, session_actor, now, limits, mailer=None, mail_reason=""):
    def manager(request, conn):
        user = session_actor(request, conn)
        if user["sandbox_role"] not in {"root", "teacher"}:
            raise HTTPException(403, "가입 관리 권한이 필요합니다.")
        return user, "teacher" if user["sandbox_role"] == "root" else "member"

    @app.get("/api/auth/signup/manage")
    def manage(request: Request, conn=Depends(db)):
        _, purpose = manager(request, conn)
        accounts = conn.execute(
            "SELECT u.id,u.name,u.identifier,u.email,s.approved FROM sandbox_accounts s JOIN users u ON s.user_id=u.id "
            "WHERE s.purpose=? AND u.active=1 ORDER BY s.approved,u.name,u.identifier",
            (purpose,),
        ).fetchall()
        return {
            "purpose": purpose,
            # Invited accounts carry a placeholder address; only a verified school mail is shown.
            "accounts": [
                {**dict(row), "email": "" if row["email"].endswith("@accounts.invalid") else row["email"]}
                for row in accounts
            ],
        }

    @app.get("/api/auth/signup/email")
    def email_signup_status():
        return {
            "enabled": mailer is not None,
            "domain": SCHOOL_DOMAIN,
            "reason": "" if mailer else mail_reason,
        }

    @app.post("/api/auth/signup/email/code")
    def send_code(data: SchoolEmail, conn=Depends(db)):
        """Send a six-digit code. The answer is the same whether or not the address already has
        an account, so the form cannot be used to find out who is registered."""
        if mailer is None:
            raise HTTPException(503, "지금은 메일 인증 가입을 쓸 수 없습니다. 담당 선생님께 문의해 주세요.")
        current = now()
        code, verification = f"{secrets.randbelow(10**6):06d}", None
        with transaction(conn):
            recent = conn.execute(
                "SELECT created_at FROM email_verifications WHERE email=? AND created_at>? ORDER BY created_at DESC",
                (data.email, stamp(current - timedelta(hours=1))),
            ).fetchall()
            if recent and current - datetime.fromisoformat(recent[0]["created_at"]) < RESEND_AFTER:
                raise HTTPException(429, "인증번호는 1분에 한 번만 다시 받을 수 있습니다.")
            if len(recent) >= CODES_PER_HOUR:
                raise HTTPException(429, "인증번호를 너무 많이 요청했습니다. 1시간 뒤 다시 시도해 주세요.")
            limits.check_mail()
            registered = conn.execute("SELECT 1 FROM users WHERE email=?", (data.email,)).fetchone()
            salt = secrets.token_hex(16)
            verification = str(uuid4())
            # A registered address still gets a row (for the resend limits) but no mail.
            conn.execute(
                "INSERT INTO email_verifications(id,email,salt,code_hash,created_at,expires_at,used_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    verification,
                    data.email,
                    salt,
                    code_hash(salt, code),
                    stamp(current),
                    stamp(current + CODE_LIFETIME),
                    stamp(current) if registered else None,
                ),
            )
        if not registered:
            try:
                mailer.send(data.email, *verification_mail(code))
            except MailUnavailable as error:
                with transaction(conn):
                    conn.execute(
                        "UPDATE email_verifications SET used_at=? WHERE id=?", (stamp(now()), verification)
                    )
                raise HTTPException(
                    503, "인증 메일을 보내지 못했습니다. 잠시 후 다시 시도해 주세요."
                ) from error
        return {
            "sent": True,
            "expires_in": int(CODE_LIFETIME.total_seconds()),
            "resend_after": int(RESEND_AFTER.total_seconds()),
        }

    @app.post("/api/auth/signup/email", status_code=201)
    def email_signup(data: EmailRegistration, conn=Depends(db)):
        """The code proves the inbox; the account then waits for a teacher like an invited one."""
        if mailer is None:
            raise HTTPException(503, "지금은 메일 인증 가입을 쓸 수 없습니다. 담당 선생님께 문의해 주세요.")
        with limits.password_work():
            hashed = PasswordHash.recommended().hash(data.password)
        wrong, left = False, 0
        with transaction(conn):
            row = conn.execute(
                "SELECT * FROM email_verifications WHERE email=? ORDER BY created_at DESC LIMIT 1",
                (data.email,),
            ).fetchone()
            if (
                not row
                or row["used_at"]
                or row["expires_at"] <= stamp(now())
                or row["attempts"] >= CODE_ATTEMPTS
            ):
                raise HTTPException(400, "인증번호가 없거나 만료되었습니다. 인증번호를 새로 받아 주세요.")
            if not secrets.compare_digest(row["code_hash"], code_hash(row["salt"], data.code)):
                # Counted in this transaction, which commits; the error is raised after it.
                conn.execute("UPDATE email_verifications SET attempts=attempts+1 WHERE id=?", (row["id"],))
                wrong, left = True, CODE_ATTEMPTS - row["attempts"] - 1
            else:
                account = Credentials.model_construct(
                    name=data.name, identifier=data.student_id, password=data.password
                )
                ident = create_account(conn, account, hashed, "member", email=data.email)
                conn.execute("UPDATE email_verifications SET used_at=? WHERE id=?", (stamp(now()), row["id"]))
                audit(
                    conn,
                    {"id": ident},
                    "sandbox",
                    "sandbox.account-registered",
                    ident,
                    {"via": "school-email"},
                )
        if wrong:
            raise HTTPException(
                400,
                f"인증번호가 맞지 않습니다. {left}번 더 입력할 수 있습니다."
                if left
                else "인증번호를 5번 틀렸습니다. 인증번호를 새로 받아 주세요.",
            )
        return {"ok": True, "pending": True}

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
