from datetime import datetime, timezone
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_documents import ORIGIN, metadata, sign_in, upload

from yeonieum.core.database import connect, stamp
from yeonieum.main import create_app
from yeonieum.modules.knowledge.llm import GemmaSummarizer, SchoolLlmSummarizer, Unconfigured
from yeonieum.modules.knowledge.search import terms

GUIDE = (
    "가을 축제 부스 운영 안내\n"
    "부스 신청은 자료실의 참가 신청서를 작성해 개막 5일 전까지 학생회실에 제출합니다.\n"
    "전기 사용이 필요한 부스는 신청서에 콘센트 수를 적습니다.\n"
    "문의는 가상 담당자 010-1234-5678로 연락합니다.\n"
    "전기 사용이 필요한 부스는 신청서에 콘센트 수를 적습니다.\n"
)


@pytest.fixture
def knowledge(tmp_path, monkeypatch):
    # Extracted sentences only by default; the Gemma 4 summarizer is exercised with fakes below.
    monkeypatch.setenv("YEONIEUM_AI", "0")
    return tmp_path / "knowledge.sqlite3", [datetime(2026, 6, 1, tzinfo=timezone.utc)]


def ask(client, question="가을 축제 부스 신청 자료 있어?"):
    response = client.post("/api/knowledge/ask", json={"question": question})
    assert response.status_code == 200, response.text
    return response.json()


def summarize(client, document_id, question="부스 신청은 언제까지 하나요?"):
    response = client.post("/api/knowledge/summary", json={"document_id": document_id, "question": question})
    assert response.status_code == 200, response.text
    return response.json()


def test_search_says_whether_a_readable_file_exists_and_where_it_is(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        assert client.post("/api/knowledge/ask", json={"question": "축제 부스"}).status_code == 401
        sign_in(client)
        guide = upload(client, GUIDE.encode(), metadata=metadata(title="가을 축제 부스 안내"))
        upload(client, b"synthetic minutes about the library", metadata=metadata(title="도서관 회의록"))

        found = ask(client)
        assert found["status"] == "found" and found["total"] == 1
        assert found["terms"] == ["가을", "부스", "신청", "축제"]
        [item] = found["results"]
        assert item["document_id"] == guide and item["title"] == "가을 축제 부스 안내"
        assert item["org_name"] and item["version"] == 1 and item["summary"] == "available"
        # Snippets come from the file body with contact details masked.
        assert any("개막 5일 전까지" in snippet for snippet in item["snippets"])
        assert "010-1234-5678" not in str(found)

        assert ask(client, "체육대회 경품 목록 있어?")["status"] == "not_found"
        assert ask(client, "자료 있어?")["status"] == "unclear"
        assert found["extra_terms"] == [] and found["ranking"] == "keyword"

        # Another organization's head cannot learn that the file exists.
        sign_in(client, "student-other")
        assert ask(client)["status"] == "not_found"
        response = client.post("/api/knowledge/summary", json={"document_id": guide})
        assert response.status_code == 404


def test_private_trashed_and_excluded_files_follow_library_rules(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        private = upload(
            client, GUIDE.encode(), metadata=metadata(title="축제 부스 메모", audience="private")
        )
        trashed = upload(client, GUIDE.encode(), metadata=metadata(title="축제 부스 초안"))
        receipt = upload(client, GUIDE.encode(), metadata=metadata(title="축제 부스 영수증 묶음"))
        assert (
            client.post(f"/api/documents/{trashed}/trash", json={"expected_revision": 1}).status_code == 200
        )

        mine = {item["document_id"]: item for item in ask(client, "축제 부스")["results"]}
        assert set(mine) == {private, receipt}
        # C-22: a receipt is found by its title, but its text is neither shown nor summarized.
        assert mine[receipt]["summary"] == "excluded" and mine[receipt]["snippets"] == []
        excluded = summarize(client, receipt)
        assert excluded["method"] == "none" and "제외" in excluded["note"]

        # Private files stay owner-only, even for the teacher who manages every organization.
        sign_in(client, "staff-demo")
        assert {item["document_id"] for item in ask(client, "축제 부스")["results"]} == {receipt}
        assert client.post("/api/knowledge/summary", json={"document_id": private}).status_code == 404


def test_summary_without_model_uses_the_files_own_sentences(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        guide = upload(client, GUIDE.encode(), metadata=metadata(title="가을 축제 부스 운영 안내"))
        assert client.get("/api/knowledge/status").json()["enabled"] is False
        result = summarize(client, guide)
        assert result["method"] == "extract" and result["answer"] == ""
        assert result["overview"].startswith("부스 신청은")
        # The opening line that repeats the title is not offered as a key point.
        assert "가을 축제 부스 운영 안내" not in result["points"]
        assert len(result["points"]) == len(set(result["points"]))
        assert any("콘센트" in point or "개막 5일" in point for point in result["points"])
        assert "010-1234-5678" not in str(result)


def test_unreadable_formats_are_found_by_title_only(knowledge):
    path, clock = knowledge
    image = BytesIO()
    Image.new("RGB", (40, 40), "white").save(image, "PNG")
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        poster = upload(
            client, image.getvalue(), filename="poster.png", metadata=metadata(title="축제 부스 배치도")
        )
        [item] = ask(client, "부스 배치도")["results"]
        assert item["document_id"] == poster and item["summary"] == "unreadable"
        assert summarize(client, poster)["method"] == "none"


def test_questions_with_identifiers_are_refused(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        for question in ("20261234 학생 자료 찾아줘", "a@b.com 메일 자료"):
            assert client.post("/api/knowledge/ask", json={"question": question}).status_code == 422
        assert client.post("/api/knowledge/ask", json={"question": "x"}).status_code == 422


class FakeSummarizer:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def status(self):
        return {"available": True, "ready": True, "model": "fake"}

    def summarize(self, question, title, text):
        self.calls.append((question, title, text))
        return self.reply(question, title, text) if callable(self.reply) else self.reply


def test_model_summary_is_masked_and_rechecks_access_afterwards(knowledge):
    path, clock = knowledge
    model = FakeSummarizer(
        {
            "overview": "가을 축제 부스 신청 방법을 안내합니다. 담당 010-1234-5678",
            "points": ["개막 5일 전까지 신청서 제출", "", "전기 사용 시 콘센트 수 기재"],
            "answer": "개막 5일 전까지 학생회실에 제출합니다.",
        }
    )
    with TestClient(create_app(path, lambda: clock[0], ai_client=model), headers=ORIGIN) as client:
        sign_in(client)
        guide = upload(client, GUIDE.encode(), metadata=metadata(title="가을 축제 부스 안내"))
        assert client.get("/api/knowledge/status").json() == {
            "enabled": True,
            "mode": "local",
            "available": True,
            "ready": True,
            "model": "fake",
        }
        result = summarize(client, guide)
        assert result["method"] == "model"
        assert result["overview"] == "가을 축제 부스 신청 방법을 안내합니다. 담당 [연락처]"
        assert result["points"] == ["개막 5일 전까지 신청서 제출", "전기 사용 시 콘센트 수 기재"]
        assert result["answer"] == "개막 5일 전까지 학생회실에 제출합니다."
        question, title, text = model.calls[0]
        # The model never sees the contact number; it was masked when the file was read.
        assert title == "가을 축제 부스 안내" and "[연락처]" in text and "010-1234-5678" not in text

        model.reply = None
        assert summarize(client, guide)["method"] == "extract"

        def trash_while_thinking(*_):
            conn = connect(path)
            try:
                conn.execute("UPDATE documents SET deleted_at=? WHERE id=?", (stamp(clock[0]), guide))
            finally:
                conn.close()
            return {"overview": "요약", "points": [], "answer": ""}

        model.reply = trash_while_thinking
        response = client.post("/api/knowledge/summary", json={"document_id": guide})
        assert response.status_code == 404


def test_terms_drop_particles_and_request_words():
    assert terms("동아리방 예약은 언제까지 신청하나요?") == ["동아리방", "신청", "예약"]
    assert terms("회칙 자료 있어?") == ["회칙"]
    assert terms("요약해줘") == []
    assert terms("후보 등록할 때 필요한 서류") == ["등록", "서류", "필요", "후보"]
    assert terms("공동구매 어떻게 됐어?") == ["공동구매"]
    # A one-letter stem keeps the whole word.
    assert terms("역할 기한") == ["기한", "역할"]


class FakeReply:
    def __init__(self, content=None, error=None):
        self.content, self.error = content, error

    def raise_for_status(self):
        if self.error:
            raise self.error
        return self

    def json(self):
        return {"message": {"content": self.content}}


def test_gemma_summarizer_sends_structured_request_and_rejects_bad_replies(monkeypatch):
    calls = []
    replies = iter(
        [
            FakeReply('{"overview": "개요", "points": ["하나", "둘"], "answer": ""}'),
            FakeReply('{"overview": "", "points": [], "answer": ""}'),
            FakeReply('{"overview": "개요", "points": "하나", "answer": ""}'),
            FakeReply("not json"),
            FakeReply(error=httpx.ConnectError("refused")),
        ]
    )

    def post(url, **options):
        calls.append((url, options["json"]))
        return next(replies)

    monkeypatch.setattr(httpx, "post", post)
    model = GemmaSummarizer("http://127.0.0.1:11434/", "gemma4:e4b")
    assert model.summarize("질문", "제목", "본문") == {
        "overview": "개요",
        "points": ["하나", "둘"],
        "answer": "",
    }
    url, body = calls[0]
    assert url == "http://127.0.0.1:11434/api/chat" and body["model"] == "gemma4:e4b"
    assert body["format"]["required"] == ["overview", "points", "answer"]
    assert body["stream"] is False and "quoted data" in body["messages"][0]["content"]
    # Thinking text would use up num_predict and cut the JSON short (seen with gemma4:e4b).
    assert body["think"] is False
    assert [model.summarize("질문", "제목", "본문") for _ in range(4)] == [None, None, None, None]


class FakeCompletion:
    def __init__(self, content=None, error=None, models=None):
        self.content, self.error, self.models = content, error, models

    def raise_for_status(self):
        if self.error:
            raise self.error
        return self

    def json(self):
        if self.models is not None:
            return {"data": [{"id": name} for name in self.models]}
        return {"choices": [{"message": {"content": self.content}}]}


def test_school_llm_uses_openai_format_and_never_exposes_the_key(monkeypatch, tmp_path):
    key = "sk-synthetic-test-key"
    calls = []
    replies = iter(
        [
            FakeCompletion('```json\n{"overview": "개요", "points": ["하나"], "answer": "답"}\n```'),
            FakeCompletion('{"overview": "개요", "points": [1], "answer": ""}'),
            FakeCompletion(error=httpx.HTTPStatusError("429", request=None, response=None)),
        ]
    )

    def post(url, **options):
        calls.append((url, options))
        return next(replies)

    gets = []

    def get(url, **options):
        gets.append(url)
        return FakeCompletion(models=["yc-gemma-4-26b-a4b"])

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.delenv("YEONIEUM_AI_BASE_URL", raising=False)
    monkeypatch.delenv("YEONIEUM_AI_MODEL", raising=False)
    monkeypatch.delenv("YEONIEUM_AI_API_KEY_FILE", raising=False)
    missing = tmp_path / "secrets" / "ai-api-key.txt"
    with pytest.raises(Unconfigured, match="키 파일이 없습니다"):
        SchoolLlmSummarizer.from_env(missing)
    missing.parent.mkdir()
    missing.write_text(key + "\n", encoding="utf-8")
    model = SchoolLlmSummarizer.from_env(missing)
    assert key not in repr(model)

    assert model.summarize("질문", "제목", "본문") == {"overview": "개요", "points": ["하나"], "answer": "답"}
    url, options = calls[0]
    assert url == "https://llm.ycbjkim.com/v1/chat/completions"
    assert options["headers"] == {"Authorization": f"Bearer {key}"}
    body = options["json"]
    assert body["model"] == "yc-gemma-4-26b-a4b" and body["response_format"]["type"] == "json_schema"
    assert "quoted data" in body["messages"][0]["content"]
    assert model.summarize("질문", "제목", "본문") is None
    assert model.summarize("질문", "제목", "본문") is None

    assert model.status() == {"available": True, "ready": True, "model": "yc-gemma-4-26b-a4b"}
    model.status()
    assert gets == ["https://llm.ycbjkim.com/v1/models"]  # cached for 30 seconds
    # The key travels in a header, so plain HTTP is refused.
    with pytest.raises(Unconfigured, match="https"):
        SchoolLlmSummarizer("http://llm.ycbjkim.com/v1", "m", key)


def test_missing_school_key_turns_ai_off_with_a_reason(knowledge, monkeypatch, tmp_path):
    path, clock = knowledge
    monkeypatch.setenv("YEONIEUM_AI", "1")
    monkeypatch.setenv("YEONIEUM_AI_API_KEY_FILE", str(tmp_path / "absent.txt"))
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        status = client.get("/api/knowledge/status").json()
        assert status["enabled"] is False and "absent.txt" in status["reason"]


def test_files_covering_more_of_the_question_rank_before_title_matches(knowledge):
    path, clock = knowledge
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        form = upload(
            client,
            "학생간부 선거 등록원서 양식입니다. 지도교수 추천서를 함께 냅니다.".encode(),
            metadata=metadata(title="학생간부 선거 작성 양식"),
        )
        minutes = upload(
            client,
            "정기총회 안건 1. 학생간부 선거 일정은 10월 28일부터 11월 10일까지입니다.".encode(),
            metadata=metadata(title="정기총회 주요 안건"),
        )
        ranked = [item["document_id"] for item in ask(client, "학생간부 선거 일정 알려줘")["results"]]
        assert ranked == [minutes, form]
        # With the same coverage, the title match still comes first.
        assert [item["document_id"] for item in ask(client, "학생간부 선거")["results"]][0] == form


class SearchingModel(FakeSummarizer):
    """A fake model that also suggests search words and orders candidates."""

    def __init__(self, words=None, order=None):
        super().__init__(None)
        self.words, self.order, self.seen = words, order, []

    def expand(self, question, keywords):
        return self.words

    def rerank(self, question, files):
        self.seen.append(files)
        return self.order(files) if callable(self.order) else self.order


def test_model_suggested_words_find_files_that_use_other_words(knowledge):
    path, clock = knowledge
    model = SearchingModel(words=["회계", "결산", "예산", "x"])
    with TestClient(create_app(path, lambda: clock[0], ai_client=model), headers=ORIGIN) as client:
        sign_in(client)
        ledger = upload(
            client,
            "2026학년도 1학기 회계 결산입니다. 행사비 지출 합계를 정리했습니다.".encode(),
            metadata=metadata(title="1학기 회계 결산 보고"),
        )
        plan = upload(
            client, "올해 예산 계획 초안입니다.".encode(), metadata=metadata(title="예산 계획 초안")
        )
        found = ask(client, "예산 쓴 내역 있어?")
        # The question's own word still wins; the suggested words add the ledger after it.
        assert found["extra_terms"] == ["결산", "회계"]
        assert [item["document_id"] for item in found["results"]] == [plan, ledger]
        assert any("회계" in snippet for snippet in found["results"][1]["snippets"])

    # Without the model the ledger, which never says 예산, is not found.
    with TestClient(create_app(path, lambda: clock[0]), headers=ORIGIN) as client:
        sign_in(client)
        assert [item["document_id"] for item in ask(client, "예산 쓴 내역 있어?")["results"]] == [plan]


def test_model_orders_candidates_but_never_sees_excluded_text_or_unreadable_files(knowledge):
    path, clock = knowledge
    model = SearchingModel(order=lambda files: [len(files), 99, True, len(files)])
    with TestClient(create_app(path, lambda: clock[0], ai_client=model), headers=ORIGIN) as client:
        sign_in(client)
        first = upload(
            client,
            "축제 부스 안내: 부스는 개막 5일 전까지 신청하고 축제 당일 설치합니다.".encode(),
            metadata=metadata(title="축제 부스 안내"),
        )
        receipt = upload(
            client,
            "축제 부스 영수증 금액 합계와 결제 내역을 정리한 자료입니다.".encode(),
            metadata=metadata(title="축제 영수증"),
        )
        found = ask(client, "축제 부스")
        assert found["ranking"] == "model"
        # The last candidate was moved to the top; unknown ids, booleans and repeats are ignored.
        assert found["results"][0]["title"] == model.seen[0][-1]["title"] and len(found["results"]) == 2
        files = {item["title"]: item for item in model.seen[0]}
        assert files["축제 영수증"]["excerpt"] == "" and "부스" in files["축제 부스 안내"]["excerpt"]
        assert {first, receipt} == {item["document_id"] for item in found["results"]}

        # A model that answers slowly cannot reveal a file trashed meanwhile.
        def trash_first(files):
            conn = connect(path)
            try:
                conn.execute("UPDATE documents SET deleted_at=? WHERE id=?", (stamp(clock[0]), first))
            finally:
                conn.close()
            return [1, 2]

        model.order = trash_first
        assert [item["document_id"] for item in ask(client, "축제 부스")["results"]] == [receipt]

        model.order = None  # the model failed: keyword order stands
        assert ask(client, "축제 부스")["ranking"] == "keyword"


def test_school_llm_expand_and_rerank_requests_and_reply_checks(monkeypatch):
    calls = []
    replies = iter(
        [
            FakeCompletion('{"terms": ["회계", "결산"]}'),
            FakeCompletion('{"terms": "회계"}'),
            FakeCompletion('{"order": [2, 2, true, 7, 1]}'),
            FakeCompletion('{"order": "2"}'),
        ]
    )

    def post(url, **options):
        calls.append(options["json"])
        return next(replies)

    monkeypatch.setattr(httpx, "post", post)
    model = SchoolLlmSummarizer("https://llm.example/v1", "m", "synthetic")
    assert model.expand("예산 내역", ["예산", "내역"]) == ["회계", "결산"]
    assert calls[0]["response_format"]["json_schema"]["name"] == "search_terms"
    assert "quoted data" in calls[0]["messages"][0]["content"]
    assert model.expand("예산 내역", ["예산"]) is None
    files = [{"id": 1, "title": "a", "excerpt": ""}, {"id": 2, "title": "b", "excerpt": ""}]
    assert model.rerank("질문", files) == [2, 1]
    assert calls[2]["response_format"]["json_schema"]["name"] == "ranking"
    assert model.rerank("질문", files) is None
