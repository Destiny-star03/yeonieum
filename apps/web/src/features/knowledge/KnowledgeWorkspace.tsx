import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../../shared/api";
import WorkspaceIcon from "../workspace/WorkspaceIcon";
import SourceManager, { type KnowledgeSources } from "./SourceManager";
import "./knowledge.css";

type Answer = {
  status: "answered" | "unanswered";
  method: "model" | "search" | "fallback";
  source: {
    document_id: string | null;
    title: string;
    version: number;
    excerpt: string;
    valid_until: string | null;
  } | null;
};
type Turn = { question: string; answer?: Answer; error?: string };

const examples = [
  "가상 동아리방 예약은 언제까지 신청하나요?",
  "가상 동아리방 열쇠는 어디서 받나요?",
  "가상 인수인계에서 전임 담당자는 뭘 정리하나요?",
];

export default function KnowledgeWorkspace({
  onOpenLibrary,
}: {
  onOpenLibrary: () => void;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState(false);
  const [sources, setSources] = useState<KnowledgeSources | null>(null);
  const [sourceError, setSourceError] = useState("");
  const latest = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  async function refreshSources() {
    try {
      setSources(await api<KnowledgeSources>("/knowledge/sources"));
      setSourceError("");
    } catch (error) {
      setSourceError((error as Error).message);
    }
  }

  useEffect(() => {
    void refreshSources();
  }, []);

  useEffect(() => {
    if (turns.length) latest.current?.scrollIntoView({ block: "nearest" });
  }, [turns]);

  async function ask(text: string, sample = false) {
    const value = text.trim();
    if (pending || value.length < 2) return;
    setPending(true);
    setQuestion("");
    setTurns((current) => [...current, { question: value }]);
    try {
      const answer = await api<Answer>("/knowledge/ask", {
        question: value,
        sample,
      });
      setTurns((current) => [
        ...current.slice(0, -1),
        { question: value, answer },
      ]);
    } catch (error) {
      setTurns((current) => [
        ...current.slice(0, -1),
        { question: value, error: (error as Error).message },
      ]);
    } finally {
      setPending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void ask(question);
  }

  return (
    <section
      className="knowledge-workspace"
      aria-labelledby="knowledge-heading"
    >
      <header className="knowledge-heading">
        <div>
          <h1 id="knowledge-heading">AI 자료 안내</h1>
          <p>연이음에 등록된 승인 자료에서 업무 질문의 근거를 찾아보세요.</p>
        </div>
        <button
          type="button"
          className="knowledge-library-link"
          onClick={onOpenLibrary}
        >
          <WorkspaceIcon name="documents" /> 자료실 열기
        </button>
      </header>

      <div className="knowledge-grid">
        <section className="knowledge-chat" aria-label="자료 안내 대화">
          <div className="knowledge-chat-header">
            <strong>자료에 질문하기</strong>
            {turns.length > 0 && (
              <button
                type="button"
                disabled={pending}
                onClick={() => {
                  setTurns([]);
                  setQuestion("");
                  input.current?.focus();
                }}
              >
                새 질문 시작
              </button>
            )}
          </div>
          <div
            className="knowledge-messages"
            role="log"
            aria-label="질문과 답변"
          >
            {turns.length === 0 && (
              <div className="knowledge-empty">
                <span className="knowledge-mark">
                  <WorkspaceIcon name="knowledge" />
                </span>
                <h2>어떤 자료를 찾고 있나요?</h2>
                <p>자료에 나온 절차, 제출 기한, 준비 사항을 질문해 보세요.</p>
                {sources?.demo && (
                  <div
                    className="knowledge-examples"
                    aria-label="가상 예시 질문"
                  >
                    {examples.map((example) => (
                      <button
                        key={example}
                        type="button"
                        onClick={() => void ask(example, true)}
                      >
                        {example}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {turns.map((turn, index) => (
              <article className="knowledge-turn" key={index}>
                <p className="knowledge-question">{turn.question}</p>
                <div className="knowledge-reply">
                  <span className="knowledge-reply-icon">
                    <WorkspaceIcon name="knowledge" />
                  </span>
                  <div className="knowledge-reply-body">
                    {turn.answer?.source ? (
                      <>
                        <p className="knowledge-answer-label">
                          {turn.answer.method === "model"
                            ? "Gemma 4가 고른 원문"
                            : "검색된 관련 원문"}
                        </p>
                        <p className="knowledge-excerpt">
                          {turn.answer.source.excerpt}
                        </p>
                        <div className="knowledge-citation">
                          <WorkspaceIcon name="documents" />
                          <span>
                            <strong>{turn.answer.source.title}</strong>
                            <small>
                              v{turn.answer.source.version}
                              {turn.answer.source.valid_until
                                ? ` · ${turn.answer.source.valid_until}까지 유효`
                                : " · 시연 자료"}
                            </small>
                          </span>
                          {turn.answer.source.document_id && (
                            <a
                              href={`/api/documents/${encodeURIComponent(turn.answer.source.document_id)}/versions/${turn.answer.source.version}/download`}
                            >
                              원본 받기
                            </a>
                          )}
                        </div>
                        {turn.answer.method === "fallback" && (
                          <p className="knowledge-reply-note">
                            Gemma 4(Ollama)에 연결하지 못해 자료 검색 결과를
                            표시했습니다.
                          </p>
                        )}
                      </>
                    ) : turn.answer || turn.error ? (
                      <>
                        <p>
                          {turn.error ||
                            "현재 열람할 수 있는 승인 자료에서 근거를 찾지 못했습니다."}
                        </p>
                        <button
                          type="button"
                          className="knowledge-text-action"
                          onClick={onOpenLibrary}
                        >
                          자료실에서 검색하기
                        </button>
                      </>
                    ) : (
                      <p className="knowledge-reply-note">
                        승인 자료에서 근거를 찾는 중…
                      </p>
                    )}
                  </div>
                </div>
              </article>
            ))}
            <div ref={latest} />
          </div>
          <form className="knowledge-composer" onSubmit={submit}>
            <div>
              <input
                ref={input}
                aria-label="질문 입력"
                placeholder="예: 행사 준비 서류에는 무엇이 있나요?"
                value={question}
                maxLength={500}
                onChange={(event) => setQuestion(event.target.value)}
              />
              <button
                type="submit"
                disabled={pending || question.trim().length < 2}
              >
                보내기
              </button>
            </div>
            <small>
              질문은 이 화면에만 표시됩니다. 개인정보는 입력하지 마세요.
            </small>
          </form>
        </section>

        <aside className="knowledge-sidebar" aria-label="답변 기준과 자료 승인">
          <section className="knowledge-panel">
            <h2>답변에 쓰는 자료</h2>
            <ul>
              <li>현재 내가 열람할 수 있는 공유 자료</li>
              <li>담당자가 승인한 최신 버전의 유효한 원문</li>
              <li>자료 제목과 버전으로 확인할 수 있는 근거</li>
            </ul>
            {sources?.demo && (
              <p className="knowledge-sample-note">
                예시 질문은 가상 문서로 답변합니다.
              </p>
            )}
          </section>
          {sources && (
            <SourceManager items={sources.items} onRefresh={refreshSources} />
          )}
          {sourceError && (
            <section className="knowledge-panel">
              <p role="alert">{sourceError}</p>
              <button
                type="button"
                className="knowledge-text-action"
                onClick={() => void refreshSources()}
              >
                다시 불러오기
              </button>
            </section>
          )}
        </aside>
      </div>
    </section>
  );
}
