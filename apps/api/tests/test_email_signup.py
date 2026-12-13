"""Student sign-up with a school mail code and teacher approval (C-45), on synthetic data."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from yeonieum.core.database import connect
from yeonieum.core.mailer import MailUnavailable, SmtpMailer
from yeonieum.main import create_app
from yeonieum.modules.access.sandbox import Credentials, create_admin

ORIGIN = "https://sandbox.example"
PASSWORD = "Test-only-password-123!"
STUDENT = "student01@yc.ac.kr"


class FakeMailer:
    def __init__(self):
        self.sent, self.fail = [], False

    def send(self, to, subject, body):
        if self.fail:
            raise MailUnavailable("메일을 보내지 못했습니다(SMTPException).")
        self.sent.append((to, subject, body))

    def code(self):
        return re.search(r"\b(\d{6})\b", self.sent[-1][2]).group(1)


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("YEONIEUM_MODE", "sandbox")
    monkeypatch.setenv("YEONIEUM_PUBLIC_ORIGIN", ORIGIN)
    database, clock, mail = (
        tmp_path / "sandbox.sqlite3",
        [datetime(2026, 12, 13, tzinfo=timezone.utc)],
        FakeMailer(),
    )
    app = create_app(database, lambda: clock[0], external_sync=False, mailer=mail)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        yield client, database, clock, mail


def ask_code(client, email=STUDENT):
    return client.post("/api/auth/signup/email/code", json={"email": email})


def register(client, code, email=STUDENT, student_id="22260065", password=PASSWORD):
    return client.post(
        "/api/auth/signup/email",
        json={
            "email": email,
            "code": code,
            "name": "가상 학생",
            "student_id": student_id,
            "password": password,
        },
    )


def login(client, identifier):
    return client.post("/api/auth/login", json={"identifier": identifier, "password": PASSWORD})


def teacher_session(client, database):
    """An administrator and an approved teacher, made the way the sandbox makes them."""
    conn = connect(database)
    try:
        create_admin(conn, Credentials(name="관리자", identifier="admin-one", password=PASSWORD))
    finally:
        conn.close()
    assert login(client, "admin-one").status_code == 200
    code = client.post("/api/auth/signup/codes").json()["code"]
    assert (
        client.post(
            "/api/auth/signup",
            json={"code": code, "identifier": "teacher-one", "name": "가상 선생님", "password": PASSWORD},
        ).status_code
        == 201
    )
    teacher_id = client.get("/api/auth/signup/manage").json()["accounts"][0]["id"]
    assert client.post(f"/api/auth/signup/{teacher_id}/teacher", json={"enabled": True}).status_code == 200
    assert login(client, "teacher-one").status_code == 200


def test_school_mail_code_then_teacher_approval(site):
    client, database, clock, mail = site
    teacher_session(client, database)  # the administrator exists only on an empty database
    assert client.get("/api/auth/signup/email").json() == {
        "enabled": True,
        "domain": "yc.ac.kr",
        "reason": "",
    }
    outside = ask_code(client, "someone@gmail.com")
    assert outside.status_code == 422 and "@yc.ac.kr" in outside.json()["detail"]
    assert ask_code(client, " Student01@YC.ac.kr ").status_code == 200
    ((to, subject, body),) = mail.sent
    assert to == STUDENT and "인증번호" in subject and "10분" in body
    first = mail.code()
    assert ask_code(client).status_code == 429  # one code a minute
    clock[0] += timedelta(seconds=61)
    assert ask_code(client).status_code == 200
    # Only the newest code counts.
    if first != mail.code():
        assert register(client, first).status_code == 400
    wrong = register(client, "000000" if mail.code() != "000000" else "111111")
    assert wrong.status_code == 400 and "번 더" in wrong.json()["detail"]
    done = register(client, mail.code())
    assert done.status_code == 201, done.text
    assert done.json() == {"ok": True, "pending": True}
    assert register(client, mail.code()).status_code == 400  # a code works once
    assert login(client, "22260065").json()["sandbox_role"] == "pending"
    assert client.get("/api/workspace").status_code == 403

    # The teacher sees the verified school address and approves with a membership.
    assert login(client, "teacher-one").status_code == 200
    [pending] = [a for a in client.get("/api/auth/signup/manage").json()["accounts"] if not a["approved"]]
    assert pending["email"] == STUDENT and pending["identifier"] == "22260065"
    assert (
        client.post(
            f"/api/auth/signup/{pending['id']}/memberships", json={"unit_ids": ["council"]}
        ).status_code
        == 200
    )
    assert login(client, "22260065").json()["sandbox_role"] == "member"

    # A registered address gets the same answer but no mail, so nobody learns who has joined.
    clock[0] += timedelta(seconds=61)
    sent = len(mail.sent)
    assert ask_code(client).status_code == 200 and len(mail.sent) == sent


def test_codes_expire_lock_after_five_misses_and_hourly_limit(site):
    client, database, clock, mail = site
    assert ask_code(client).status_code == 200
    clock[0] += timedelta(minutes=10, seconds=1)
    assert register(client, mail.code()).status_code == 400  # expired

    clock[0] += timedelta(seconds=61)
    ask_code(client)
    right = mail.code()
    miss = "000000" if right != "000000" else "111111"
    for left in (4, 3, 2, 1):
        assert f"{left}번 더" in register(client, miss).json()["detail"]
    assert "새로 받아" in register(client, miss).json()["detail"]
    assert register(client, right).status_code == 400  # locked even with the right code

    for _ in range(3):
        clock[0] += timedelta(seconds=61)
        assert ask_code(client).status_code == 200
    clock[0] += timedelta(seconds=61)
    assert ask_code(client).status_code == 429  # five codes an hour
    with connect(database) as conn:
        hashes = [row[0] for row in conn.execute("SELECT code_hash FROM email_verifications")]
    # Codes are stored only as salted hashes.
    assert all(len(value) == 64 and not re.fullmatch(r"\d{6}", value) for value in hashes)


def test_failed_mail_voids_the_code_and_errors_never_echo_passwords(site):
    client, database, clock, mail = site
    mail.fail = True
    failed = ask_code(client)
    assert failed.status_code == 503 and "보내지 못했습니다" in failed.json()["detail"]
    with connect(database) as conn:
        assert conn.execute("SELECT used_at FROM email_verifications").fetchone()[0] is not None
    secret = "short1!"
    response = register(client, "123456", password=secret)
    assert response.status_code == 422 and secret not in response.text
    assert register(client, "123456", student_id="2226").status_code == 422


def test_without_mail_settings_email_signup_is_off(tmp_path, monkeypatch):
    monkeypatch.setenv("YEONIEUM_MODE", "sandbox")
    monkeypatch.setenv("YEONIEUM_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.delenv("YEONIEUM_SMTP_HOST", raising=False)
    app = create_app(tmp_path / "sandbox.sqlite3", external_sync=False)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        status = client.get("/api/auth/signup/email").json()
        assert status["enabled"] is False and status["reason"]
        assert ask_code(client).status_code == 503


def test_smtp_mailer_needs_an_encrypted_port_and_hides_secrets(monkeypatch, tmp_path):
    with pytest.raises(MailUnavailable):
        SmtpMailer("smtp.example", 25, "sender@example.com", "pw", "sender@example.com")
    monkeypatch.setenv("YEONIEUM_SMTP_HOST", "smtp.example")
    monkeypatch.setenv("YEONIEUM_SMTP_USERNAME", "sender@example.com")
    with pytest.raises(MailUnavailable, match="비밀번호 파일"):
        SmtpMailer.from_env(tmp_path / "missing.txt")
    secret = tmp_path / "smtp-password.txt"
    secret.write_text("synthetic-app-password\n", encoding="utf-8")
    mailer = SmtpMailer.from_env(secret)
    assert "synthetic-app-password" not in repr(mailer) and mailer.port == 587

    class Refusing:
        def __init__(self, *args, **kwargs):
            raise OSError("connection refused by smtp.example for sender@example.com")

    monkeypatch.setattr("smtplib.SMTP", Refusing)
    with pytest.raises(MailUnavailable) as caught:
        mailer.send("student01@yc.ac.kr", "제목", "본문")
    assert "sender@example.com" not in str(caught.value) and "synthetic" not in str(caught.value)
