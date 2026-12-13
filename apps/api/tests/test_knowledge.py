from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from test_documents import ORIGIN, detail, metadata, sign_in, upload

from yeonieum.core.database import connect, stamp
from yeonieum.main import create_app
from yeonieum.modules.knowledge.answer import DEMO_EXCERPTS, GemmaSelector

EXCERPT = "가을 축제 부스 신청은 자료실의 참가 신청서를 작성해 개막 5일 전까지 제출합니다."
QUESTION = "가을 축제 부스 신청은 언제까지 하나요?"


@pytest.fixture
def knowledge(tmp_path, monkeypatch):
    # Keyword search only by default; the Gemma 4 selector is exercised with fakes below.
    monkeypatch.setenv("YEONIEUM_AI", "0")
    monkeypatch.delenv("YEONIEUM_KNOWLEDGE_SAMPLE", raising=False)
    return tmp_path / "knowledge.sqlite3", [datetime(2026, 6, 1, tzinfo=timezone.utc)]


def teacher(client):
    """C-26: the teacher in charge approves; the teacher manages every live organization."""
    sign_in(client, "staff-demo")


def approve(client, doc, excerpt=EXCERPT, valid_until="2026-06-03", confirmed=True, revision=None):
    return client.post(
        f"/api/knowledge/sources/{doc}/approve",
        json={
            "expected_revision": revision or detail(client, doc)["revision"],
            "excerpt": excerpt,
            "valid_until": valid_until,
            "confirmed": confirmed,
        },
    )


def ask(client, question=QUESTION):
    response = client.post("/api/knowledge/ask", json={"question": question})
    assert response.status_code == 200, response.text
    return response.json()


def test_knowledge_approval_is_separate_and_current_reader_scope_applies(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        assert client.post("/api/knowledge/ask", json={"question": QUESTION}).status_code == 401
        sign_in(client)
        document = upload(client, EXCERPT.encode(), metadata=metadata(title="가을 축제 부스 안내"))
        private = upload(client, EXCERPT.encode(), metadata=metadata(audience="private"))
        assert ask(client)["status"] == "unanswered"
        # A student organization head manages the library item but does not approve AI knowledge.
        assert client.get("/api/knowledge/sources").json()["items"] == []
        assert approve(client, document).status_code == 404
        teacher(client)
        assert {item["document_id"] for item in client.get("/api/knowledge/sources").json()["items"]} == {
            document
        }
        assert approve(client, private, revision=1).status_code == 404
        assert approve(client, document, "이 문장은 원문에 없는 별도의 안내입니다.").status_code == 422
        assert approve(client, document, confirmed=False).status_code == 422
        approved = approve(client, document)
        assert approved.status_code == 200, approved.text
        sign_in(client)
        assert ask(client)["source"] == {
            "document_id": document,
            "title": "가을 축제 부스 안내",
            "version": 1,
            "excerpt": EXCERPT,
            "valid_until": "2026-06-03",
        }
        assert ask(client, "도서관의 정기 휴관일은 언제인가요?")["status"] == "unanswered"
        sign_in(client, "student-other")
        assert ask(client)["source"] is None
        forged = client.post(
            f"/api/knowledge/sources/{document}/approve",
            json={
                "expected_revision": 1,
                "excerpt": EXCERPT,
                "valid_until": "2026-06-03",
                "confirmed": True,
            },
        )
        assert forged.status_code == 404
        assert client.get("/api/knowledge/sources").json()["items"] == []


def test_knowledge_expires_in_kst_and_document_revision_requires_new_approval(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        document = upload(client, EXCERPT.encode())
        teacher(client)
        assert approve(client, document, valid_until="2026-06-01").status_code == 200
        clock[0] += timedelta(hours=14, minutes=59)
        sign_in(client)
        assert ask(client)["status"] == "answered"
        clock[0] += timedelta(minutes=1)
        assert ask(client)["status"] == "unanswered"
        teacher(client)
        assert approve(client, document).status_code == 200
        sign_in(client)
        revision = detail(client, document)["revision"]
        upload(
            client,
            (EXCERPT + " 추가 안내").encode(),
            metadata=None,
            document_id=document,
            expected_revision=revision,
        )
        assert ask(client)["status"] == "unanswered"
        teacher(client)
        assert client.get("/api/knowledge/sources").json()["items"][0]["status"] == "stale"
        assert approve(client, document).status_code == 200
        sign_in(client)
        assert ask(client)["source"]["version"] == 2
        teacher(client)
        approval_id = client.get("/api/knowledge/sources").json()["items"][0]["approval_id"]
        assert (
            client.post(
                f"/api/knowledge/sources/{document}/revoke", json={"approval_id": approval_id}
            ).status_code
            == 200
        )
        sign_in(client)
        assert ask(client)["status"] == "unanswered"


def test_knowledge_requires_no_identifiers_in_question_or_approved_excerpt(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        sensitive = EXCERPT + " 문의는 010-1234-5678로 연락합니다."
        document = upload(client, sensitive.encode())
        teacher(client)
        assert approve(client, document, sensitive).status_code == 422
        assert approve(client, document).status_code == 200
        assert (
            client.post("/api/knowledge/ask", json={"question": "20261234의 자료를 찾아줘"}).status_code
            == 422
        )
        assert client.post("/api/knowledge/ask", json={"question": "    "}).status_code == 422


def test_demo_sources_only_answer_sample_requests(knowledge, monkeypatch):
    path, clock = knowledge
    monkeypatch.setenv("YEONIEUM_KNOWLEDGE_SAMPLE", "1")
    question = "가상 동아리방 예약은 언제까지 신청하나요?"
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        assert ask(client, question)["source"] is None
        sample = client.post("/api/knowledge/ask", json={"question": question, "sample": True}).json()
        assert sample["source"]["document_id"] is None
        assert "사용일 3일 전까지" in sample["source"]["excerpt"]


def test_knowledge_falls_back_when_local_model_fails_and_rechecks_approval_after_model(
    knowledge, monkeypatch
):
    path, clock = knowledge
    monkeypatch.setenv("YEONIEUM_AI", "1")
    monkeypatch.setattr(GemmaSelector, "pick", lambda *_: None)
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        document = upload(client, EXCERPT.encode())
        teacher(client)
        assert approve(client, document).status_code == 200
        assert ask(client)["method"] == "fallback"

        def revoke_while_thinking(*_):
            conn = connect(path)
            try:
                conn.execute(
                    "UPDATE knowledge_approvals SET revoked_at=? WHERE document_id=?",
                    (stamp(clock[0]), document),
                )
            finally:
                conn.close()
            return 1

        monkeypatch.setattr(GemmaSelector, "pick", revoke_while_thinking)
        assert ask(client)["source"] is None


class FakeReply:
    def __init__(self, content=None, error=None):
        self.content, self.error = content, error

    def raise_for_status(self):
        if self.error:
            raise self.error
        return self

    def json(self):
        return {"message": {"content": self.content}}


def test_gemma_selector_sends_structured_request_and_accepts_only_offered_ids(monkeypatch):
    calls = []
    replies = iter(
        [
            FakeReply('{"choice": 2}'),
            FakeReply('{"choice": 7}'),
            FakeReply('{"choice": "1"}'),
            FakeReply("not json"),
            FakeReply(error=httpx.ConnectError("refused")),
        ]
    )

    def post(url, **options):
        calls.append((url, options["json"]))
        return next(replies)

    monkeypatch.setattr(httpx, "post", post)
    selector = GemmaSelector("http://127.0.0.1:11434/", "gemma4:e4b")
    excerpts = DEMO_EXCERPTS[:2]
    assert selector.pick("동아리방 열쇠", excerpts) == 2
    url, body = calls[0]
    assert url == "http://127.0.0.1:11434/api/chat" and body["model"] == "gemma4:e4b"
    assert body["format"]["properties"]["choice"]["enum"] == [0, 1, 2]
    assert body["stream"] is False and body["options"]["temperature"] == 0
    assert "quoted data" in body["messages"][0]["content"]
    assert [selector.pick("질문", excerpts) for _ in range(4)] == [None, None, None, None]


def test_ai_off_switch_disables_the_knowledge_model_too(knowledge, monkeypatch):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        document = upload(client, EXCERPT.encode())
        teacher(client)
        assert approve(client, document).status_code == 200
        assert ask(client)["method"] == "search"
