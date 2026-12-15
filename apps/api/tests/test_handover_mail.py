"""Handovers written and sent like a letter (C-44), with synthetic accounts and files."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from test_documents import ORIGIN, detail, metadata, sign_in, upload

from yeonieum.core.database import connect, stamp
from yeonieum.main import create_app


@pytest.fixture
def mail(tmp_path):
    path = tmp_path / "handover.sqlite3"
    clock = [datetime(datetime.now(timezone.utc).year, 6, 1, tzinfo=timezone.utc)]
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        vice = me(client, "student-vice")
        chair = me(client, "student-chair")
        yield client, path, chair, vice


def me(client, name):
    sign_in(client, name)
    return client.get("/api/me").json()


def send(client, **changes):
    return client.post(
        "/api/handovers/send",
        json={
            "org_id": "council",
            "to_user_id": changes.pop("to"),
            "title": "가상 학생회 업무 인계",
            "message": "행사 자료와 남은 일을 보냅니다.",
            **changes,
        },
    )


def mailbox(client):
    response = client.get("/api/handovers/mailbox")
    assert response.status_code == 200, response.text
    return response.json()


def test_letter_is_sent_read_downloaded_checked_and_completed(mail):
    client, path, chair, vice = mail
    guide = upload(client, b"synthetic festival guide v1", metadata=metadata(title="가상 축제 안내"))
    sent = send(client, to=vice["id"], documents=[guide], tasks=[{"title": "협력 업체 연락처 정리"}])
    assert sent.status_code == 200, sent.text
    ident = sent.json()["id"]
    # A newer version later does not change what was sent.
    upload(
        client,
        b"synthetic festival guide v2",
        metadata=None,
        document_id=guide,
        expected_revision=detail(client, guide)["revision"],
    )
    [mine] = mailbox(client)["sent"]
    assert mine["to_name"] and mine["message"] == "행사 자료와 남은 일을 보냅니다." and mine["checked"] == 0

    sign_in(client, "student-vice")
    box = mailbox(client)
    assert box["unread"] == 1 and client.get("/api/handovers/unread").json() == {"count": 1}
    [letter] = box["inbox"]
    # Attachments come first, then tasks, in the order they were written.
    attachment, task = letter["items"]
    assert attachment["file"]["filename"] == "meeting.txt" and attachment["file"]["version"] == 1
    assert task["kind"] == "task" and task["file"] is None
    assert client.post(f"/api/handovers/{ident}/read").json() == {"ok": True}
    assert client.get("/api/handovers/unread").json() == {"count": 0}
    # Opening it does not change the revision the checks depend on.
    assert client.get(f"/api/handovers/{ident}").json()["revision"] == letter["revision"]

    downloaded = client.get(f"/api/handovers/{ident}/items/{attachment['id']}/file")
    assert downloaded.status_code == 200 and downloaded.content == b"synthetic festival guide v1"
    revision = letter["revision"]
    for item in letter["items"]:
        assert (
            client.post(
                f"/api/handovers/{ident}/items/{item['id']}/check", json={"expected_revision": revision}
            ).status_code
            == 200
        )
        revision += 1
    assert (
        client.post(f"/api/handovers/{ident}/complete", json={"expected_revision": revision}).status_code
        == 200
    )

    sign_in(client)
    [mine] = mailbox(client)["sent"]
    assert mine["completed_at"] and mine["checked"] == 2
    # Someone outside the letter and the organization sees neither it nor its file.
    sign_in(client, "student-other")
    assert client.get(f"/api/handovers/{ident}").status_code == 404
    assert client.get(f"/api/handovers/{ident}/items/{attachment['id']}/file").status_code == 404
    with connect(path) as conn:
        actions = {row[0] for row in conn.execute("SELECT action FROM audit WHERE action LIKE 'handover.%'")}
    assert {"handover.sent", "handover.attachment-downloaded", "handover.completed"} <= actions


def test_only_shared_readable_files_and_real_recipients_can_be_sent(mail):
    client, path, chair, vice = mail
    private = upload(client, b"synthetic memo", metadata=metadata(title="내 메모", audience="private"))
    options = client.get("/api/handovers/reference-options?org_id=council").json()
    assert private not in {document["id"] for document in options["documents"]}
    assert send(client, to=vice["id"], documents=[private]).status_code == 404
    assert send(client, to=vice["id"]).status_code == 422  # nothing to hand over
    assert send(client, to=chair["id"], tasks=[{"title": "자기 자신에게"}]).status_code == 422
    other = me(client, "student-other")
    sign_in(client)
    assert send(client, to=other["id"], tasks=[{"title": "다른 단체 사람"}]).status_code == 422
    # Only the teacher or the organization head may send in someone else's name.
    sign_in(client, "student-vice")
    assert (
        send(client, to=other["id"], from_user_id=chair["id"], tasks=[{"title": "대리"}]).status_code == 403
    )
    sign_in(client, "staff-demo")
    teacher_sent = send(
        client, to=vice["id"], from_user_id=chair["id"], tasks=[{"title": "선생님 대리 인계"}]
    )
    assert teacher_sent.status_code == 200, teacher_sent.text
    assert [entry["id"] for entry in mailbox(client)["sent"]] == [teacher_sent.json()["id"]]


def test_recipient_keeps_the_letter_after_losing_the_role_and_purged_files_disappear(mail):
    client, path, chair, vice = mail
    guide = upload(client, b"synthetic guide", metadata=metadata(title="가상 안내"))
    ident = send(client, to=vice["id"], documents=[guide]).json()["id"]
    with connect(path) as conn:
        conn.execute(
            "UPDATE assignments SET revoked_at=? WHERE user_id=?",
            (stamp(datetime.now(timezone.utc)), vice["id"]),
        )
    sign_in(client, "student-vice")
    [letter] = mailbox(client)["inbox"]
    item = letter["items"][0]
    # Library access is gone, but the letter and its attachment stay with the recipient.
    assert item["file"]["available"] is True and item["file"]["in_library"] is False
    assert client.get(f"/api/handovers/{ident}/items/{item['id']}/file").status_code == 200

    sign_in(client)
    assert client.post(f"/api/documents/{guide}/trash", json={"expected_revision": 1}).status_code == 200
    assert client.post(f"/api/documents/{guide}/purge", json={"expected_revision": 2}).status_code == 200
    sign_in(client, "student-vice")
    [letter] = mailbox(client)["inbox"]
    assert letter["items"][0]["file"]["available"] is False
    assert client.get(f"/api/handovers/{ident}/items/{item['id']}/file").status_code == 404


def test_compose_offers_only_organizations_with_someone_to_send_to(mail):
    client, path, chair, vice = mail
    # The chair heads the council and may send in another officer's name; the vice may not.
    council = next(org for org in client.get("/api/handovers/options").json()["organizations"])
    assert council["choose_sender"] is True
    sign_in(client, "student-vice")
    options = client.get("/api/handovers/options").json()
    council = next(org for org in options["organizations"] if org["id"] == "council")
    assert council["can_send"] is True and council["choose_sender"] is False
    assert chair["id"] in {person["id"] for person in options["people"]["council"]}
    sign_in(client, "staff-demo")
    options = client.get("/api/handovers/options").json()
    for org in options["organizations"]:
        assert org["choose_sender"] is True
        # An organization nobody currently holds a role in cannot send anything.
        if not options["senders"][org["id"]]:
            assert org["can_send"] is False


def test_items_keep_the_order_they_were_written_in(mail):
    client, path, chair, vice = mail
    files = [
        upload(client, f"synthetic {n}".encode(), metadata=metadata(title=f"자료 {n}")) for n in range(3)
    ]
    tasks = [{"title": f"할 일 {n}"} for n in range(3)]
    ident = send(client, to=vice["id"], documents=files, tasks=tasks).json()["id"]
    items = client.get(f"/api/handovers/{ident}").json()["items"]
    assert [item["title"] for item in items] == [
        "자료 0",
        "자료 1",
        "자료 2",
        "할 일 0",
        "할 일 1",
        "할 일 2",
    ]
