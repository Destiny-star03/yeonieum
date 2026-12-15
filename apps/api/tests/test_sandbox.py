import hashlib
import io
import json

from botocore.response import StreamingBody
from fastapi.testclient import TestClient

from yeonieum.core.database import connect
from yeonieum.main import create_app
from yeonieum.modules.access.sandbox import Credentials, create_admin
from yeonieum.modules.calendar.dynamo_cache import DynamoCalendarCache
from yeonieum.modules.documents.storage import FileStore

ORIGIN = "https://sandbox.example"
PASSWORD = "Test-only-password-123!"


def test_sandbox_signup_requires_managed_invites_and_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("YEONIEUM_MODE", "sandbox")
    monkeypatch.setenv("YEONIEUM_PUBLIC_ORIGIN", ORIGIN)
    database = tmp_path / "sandbox.sqlite3"
    app = create_app(database, external_sync=False)

    def client():
        return TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN})

    def login(account, identifier):
        return account.post("/api/auth/login", json={"identifier": identifier, "password": PASSWORD})

    def signup(account, code, identifier):
        return account.post(
            "/api/auth/signup",
            json={"code": code, "identifier": identifier, "name": identifier, "password": PASSWORD},
        )

    with client() as admin, client() as teacher, client() as member:
        conn = connect(database)
        try:
            assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
            assert login(admin, "missing").status_code == 401
            create_admin(
                conn, Credentials(identifier="sandbox-admin", name="연이음 관리자", password=PASSWORD)
            )
        finally:
            conn.close()
        logged_in = login(admin, "sandbox-admin")
        assert logged_in.json()["sandbox_role"] == "root"
        assert "Secure" in logged_in.headers["set-cookie"]
        assert admin.get("/api/workspace").status_code == 403
        assert admin.get("/api/invitations/outbox").status_code == 404
        assert member.post("/api/auth/signup/codes").status_code == 401
        assert (
            admin.post("/api/auth/signup/codes", headers={"origin": "https://elsewhere.example"}).status_code
            == 403
        )
        code = admin.post("/api/auth/signup/codes").json()["code"]
        assert signup(teacher, code, "teacher-one").status_code == 201
        assert signup(member, code, "teacher-two").status_code == 400
        assert login(teacher, "teacher-one").json()["sandbox_role"] == "pending"
        assert teacher.get("/api/workspace").status_code == 403
        teacher_id = admin.get("/api/auth/signup/manage").json()["accounts"][0]["id"]
        permission = f"/api/auth/signup/{teacher_id}/teacher"
        assert teacher.post(permission, json={"enabled": True}).status_code == 403
        assert admin.post(permission, json={"enabled": True}).status_code == 200
        assert teacher.get("/api/workspace").status_code == 200
        code = teacher.post("/api/auth/signup/codes").json()["code"]
        assert signup(member, code, "student-one").status_code == 201
        assert login(member, "student-one").json()["sandbox_role"] == "pending"
        member_id = teacher.get("/api/auth/signup/manage").json()["accounts"][0]["id"]
        assert member.get("/api/documents").status_code == 403
        assert (
            teacher.post(
                f"/api/auth/signup/{member_id}/memberships", json={"unit_ids": ["council"]}
            ).status_code
            == 200
        )
        assert member.get("/api/workspace").status_code == 200
        assert admin.post(permission, json={"enabled": False}).status_code == 200
        assert teacher.get("/api/workspace").status_code == 401


def test_s3_file_verification_uses_only_temporary_reads(tmp_path):
    class S3:
        def put_object(self, **request):
            assert request["Key"] == f"documents/{key}"
            assert request["IfNoneMatch"] == "*"
            self.content = request["Body"].read()

        def get_object(self, **request):
            assert request["Bucket"] == "private-documents"
            return {
                "ContentLength": len(self.content),
                "Body": StreamingBody(io.BytesIO(self.content), len(self.content)),
            }

    store = FileStore(tmp_path, S3(), "private-documents", "documents")
    key = "0" * 32
    data = b"document bytes"
    digest = hashlib.sha256(data).hexdigest()
    store.path(key).write_bytes(data)
    store.publish(key, digest)
    store.path(key).unlink()
    with store.verified({"storage_key": key, "size": len(data), "checksum": digest}) as file:
        assert file.read_bytes() == data
    assert not file.exists()


def test_dynamo_cache_retains_last_good_events_after_fetch_failure():
    class Dynamo:
        def get_item(self, **request):
            assert request["Key"] == {"cache_key": {"S": "school#2026"}}
            return {"Item": self.item}

        def put_item(self, **request):
            self.item = request["Item"]

    backend = Dynamo()
    cache = DynamoCalendarCache(backend, "official-calendar")
    at = "2026-12-01T00:00:00+00:00"
    events = [{"key": "first", "title": "공식 일정"}]
    cache.save("school", "2026", at, events, None, "")
    cache.save("school", "2026", "2026-12-02T00:00:00+00:00", None, cache.load("school", "2026"), "error")
    saved = json.loads(backend.item["payload"]["S"])
    assert saved["events"] == events
    assert saved["last_success"] == at
    assert saved["last_error"] == "error"
