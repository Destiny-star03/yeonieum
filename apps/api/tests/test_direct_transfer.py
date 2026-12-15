"""Direct S3 transfers (architecture doc 6.2): presigned POST upload, server-side verification, signed
download links for files over the API Gateway response limit. Uses a fake S3 client."""

import hashlib
import io
from datetime import datetime, timezone
from urllib.parse import unquote

import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from fastapi.testclient import TestClient

from yeonieum.main import create_app
from yeonieum.modules.documents.storage import DIRECT_DOWNLOAD_BYTES

ORIGIN = {"origin": "http://localhost:5173"}
PASSWORD = "Yeonieum-demo-2026!"


class FakeS3:
    def __init__(self):
        self.objects, self.posts, self.links = {}, [], []

    def generate_presigned_post(self, Bucket, Key, Conditions, ExpiresIn):
        self.posts.append({"bucket": Bucket, "key": Key, "conditions": Conditions, "expires": ExpiresIn})
        return {"url": f"https://{Bucket}.s3.amazonaws.com/", "fields": {"key": Key, "policy": "signed"}}

    def put_object(self, Bucket, Key, Body, **_):
        assert Key not in self.objects
        self.objects[Key] = Body.read()

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        data = self.objects[Key]
        return {"ContentLength": len(data), "Body": StreamingBody(io.BytesIO(data), len(data))}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        self.links.append(Params)
        return f"https://signed.example/{Params['Key']}"


@pytest.fixture
def direct(tmp_path):
    s3 = FakeS3()
    clock = [datetime(datetime.now(timezone.utc).year, 6, 1, tzinfo=timezone.utc)]
    app = create_app(tmp_path / "direct.sqlite3", lambda: clock[0], storage_client=(s3, "files-bucket"))
    with TestClient(app, headers=ORIGIN) as client:
        assert (
            client.post(
                "/api/auth/login", json={"identifier": "student-chair", "password": PASSWORD}
            ).status_code
            == 200
        )
        yield client, s3, app


def prepare(client, content, filename="meeting.txt"):
    return client.post(
        "/api/documents/uploads",
        json={
            "metadata": {
                "unit_id": "software",
                "title": "가상 회의록",
                "academic_year": 2026,
                "audience": "unit",
            },
            "filename": filename,
            "size": len(content),
            "checksum": hashlib.sha256(content).hexdigest(),
        },
    )


def upload_direct(client, s3, content, sent=None):
    session = prepare(client, content).json()
    s3.objects[session["direct"]["fields"]["key"]] = content if sent is None else sent  # the browser's POST
    return session, client.post(f"/api/documents/uploads/{session['id']}/complete")


def test_presigned_post_accepts_exactly_the_declared_size(direct):
    client, s3, _ = direct
    session = prepare(client, b"synthetic v1").json()
    assert session["direct"]["url"] == "https://files-bucket.s3.amazonaws.com/"
    assert session["direct"]["fields"]["key"] == f"staging/{session['id']}"
    (post,) = s3.posts
    assert post["conditions"] == [["content-length-range", 12, 12]]
    assert post["expires"] <= 300
    # resuming a pending upload hands out a fresh form for the same staging key
    resumed = client.get(f"/api/documents/uploads/{session['id']}").json()
    assert resumed["direct"]["fields"]["key"] == f"staging/{session['id']}"
    assert len(s3.posts) == 2


def test_complete_verifies_publishes_and_removes_the_staged_copy(direct):
    client, s3, _ = direct
    session, done = upload_direct(client, s3, b"synthetic v1")
    assert done.status_code == 200 and done.json()["state"] == "READY"
    assert f"staging/{session['id']}" not in s3.objects
    published = [k for k in s3.objects if k.startswith("documents/")]
    assert [s3.objects[k] for k in published] == [b"synthetic v1"]
    document = client.get(f"/api/documents/{done.json()['id']}").json()
    assert document["title"] == "가상 회의록"
    # the same upload cannot be completed twice
    assert client.post(f"/api/documents/uploads/{session['id']}/complete").status_code == 409


def test_tampered_or_missing_bytes_are_rejected_and_nothing_is_registered(direct):
    client, s3, _ = direct
    session, done = upload_direct(client, s3, b"synthetic v1", sent=b"synthetic v2")
    assert done.status_code == 422
    assert client.get(f"/api/documents/uploads/{session['id']}").json()["state"] == "REJECTED"
    assert not any(k.startswith(("documents/", "staging/")) for k in s3.objects)

    missing = prepare(client, b"never sent").json()
    assert client.post(f"/api/documents/uploads/{missing['id']}/complete").status_code == 409
    assert client.get(f"/api/documents/uploads/{missing['id']}").json()["state"] == "REJECTED"
    assert client.get("/api/documents", params={"academic_year": 2026}).json()["total"] == 0


def test_large_downloads_use_a_signed_link_only_after_the_permission_check(direct):
    client, s3, app = direct
    small = upload_direct(client, s3, b"synthetic v1")[1].json()["id"]
    big_content = b"a" * (DIRECT_DOWNLOAD_BYTES + 1)
    big = upload_direct(client, s3, big_content)[1].json()["id"]

    streamed = client.get(f"/api/documents/{small}/versions/1/download")
    assert streamed.status_code == 200 and streamed.content == b"synthetic v1"

    redirected = client.get(f"/api/documents/{big}/versions/1/download", follow_redirects=False)
    assert redirected.status_code == 303
    assert redirected.headers["location"].startswith("https://signed.example/documents/")
    (params,) = s3.links
    assert unquote(params["ResponseContentDisposition"]) == "attachment; filename*=UTF-8''meeting.txt"

    with TestClient(app, headers=ORIGIN) as outsider:
        assert (
            outsider.post(
                "/api/auth/login", json={"identifier": "student-other", "password": PASSWORD}
            ).status_code
            == 200
        )
        assert (
            outsider.get(f"/api/documents/{big}/versions/1/download", follow_redirects=False).status_code
            == 404
        )
    assert len(s3.links) == 1


def test_local_mode_keeps_streaming_uploads(tmp_path):
    app = create_app(tmp_path / "local.sqlite3")
    with TestClient(app, headers=ORIGIN) as client:
        assert (
            client.post(
                "/api/auth/login", json={"identifier": "student-chair", "password": PASSWORD}
            ).status_code
            == 200
        )
        session = prepare(client, b"synthetic v1").json()
        assert "direct" not in session
        assert client.post(f"/api/documents/uploads/{session['id']}/complete").status_code == 404
        assert (
            client.put(f"/api/documents/uploads/{session['id']}/content", content=b"synthetic v1").status_code
            == 200
        )
