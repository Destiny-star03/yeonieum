import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../../shared/api";
import WorkspaceIcon from "../workspace/WorkspaceIcon";
import "./knowledge.css";

type Result = {
  document_id: string;
  title: string;
  org_name: string;
  folder: string | null;
  academic_year: number;
  audience: string;
  version: number;
  filename: string;
  updated_at: string;
  summary: "available" | "unreadable" | "excluded";
  snippets: string[];
};
type Found = {
  status: "found" | "not_found" | "unclear";
  terms: string[];
  extra_terms: string[];
  ranking: "model" | "keyword";
  total: number;
  results: Result[];
};
type Summary = {
  document_id: string;
  version: number;
  method: "model" | "extract" | "none";
  overview?: string;
  points?: string[];
  answer?: string;
  note?: string;
};
type SummaryState = Summary | "loading" | { error: string };
type Turn = {
  key: number;
  question: string;
  found?: Found;
  error?: string;
  selected?: string;
  summaries: Record<string, SummaryState>;
};
type Status = {
  enabled: boolean;
  mode?: "local" | "api";
  available?: boolean;
  ready?: boolean;
  model?: string;
  reason?: string;
};

const examples = [
  "가을 축제 부스 신청 자료 있어?",
  "정기총회 회의록 요약해줘",
  "동아리방 사용 규칙 알려줘",
];

/** What Gemma did for this search, in one line; nothing when it was not used. */
function searchNote(found: Found) {
  const extra = found.extra_terms.length
    ? `‘${found.extra_terms.join(", ")}’도 함께 찾`
    : "";
  if (extra && found.ranking === "model")
    return `Gemma가 ${extra}고, 질문에 맞는 순서로 정렬했습니다.`;
  if (extra) return `Gemma가 ${extra}았습니다.`;
  if (found.ranking === "model")
    return "Gemma가 질문에 맞는 순서로 정렬했습니다.";
  return "";
}

function place(result: Result) {
  return [
    result.org_name,
    `${result.academic_year}학년도`,
    result.folder,
    result.audience === "private" ? "개인 보관" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function SummaryCard({
  result,
  state,
  onOpen,
  onRetry,
}: {
  result: Result;
  state: SummaryState | undefined;
  onOpen: () => void;
  onRetry: () => void;
}) {
  return (
    <article className="knowledge-card" aria-label={`${result.title} 요약`}>
      <header>
        <span className="knowledge-file">
          <WorkspaceIcon name="documents" />
        </span>
        <div>
          <h3>{result.title}</h3>
          <p>
            {place(result)} · v{result.version}
          </p>
        </div>
      </header>
      {state === undefined || state === "loading" ? (
        <div className="knowledge-summary-pending" role="status">
          <p>자료 내용을 요약하는 중…</p>
          <span />
          <span />
          <span />
        </div>
      ) : "error" in state ? (
        <div className="knowledge-summary-pending">
          <p role="alert">{state.error}</p>
          <button
            type="button"
            className="knowledge-text-action"
            onClick={onRetry}
          >
            다시 요약하기
          </button>
        </div>
      ) : state.method === "none" ? (
        <p className="knowledge-card-note">{state.note}</p>
      ) : (
        <>
          {state.answer && (
            <div className="knowledge-answer">
              <strong>질문에 대한 답</strong>
              <p>{state.answer}</p>
            </div>
          )}
          <p className="knowledge-overview">{state.overview}</p>
          {state.points && state.points.length > 0 && (
            <ul className="knowledge-points">
              {state.points.map((point, index) => (
                <li key={index}>{point}</li>
              ))}
            </ul>
          )}
          <p className="knowledge-card-note">
            {state.method === "model"
              ? "Gemma 4가 요약했습니다. 중요한 내용은 원본으로 확인해 주세요."
              : "AI에 연결하지 못해 자료 본문에서 관련 문장을 골라 보여 줍니다."}
          </p>
        </>
      )}
      <footer>
        <button type="button" className="knowledge-open" onClick={onOpen}>
          자료실에서 열기
        </button>
        <a
          href={`/api/documents/${encodeURIComponent(result.document_id)}/versions/${result.version}/download`}
        >
          원본 받기
        </a>
      </footer>
    </article>
  );
}

export default function KnowledgeWorkspace({
  onOpenLibrary,
  onOpenDocument,
}: {
  onOpenLibrary: () => void;
  onOpenDocument: (id: string) => void;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const latest = useRef<HTMLDivElement>(null);
  const nextKey = useRef(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let alive = true;
    const refresh = () =>
      api<Status>("/knowledge/status")
        .then((value) => alive && setStatus(value))
        .catch(() => alive && setStatus(null));
    void refresh();
    // The school LLM server can go down or come back while the page is open.
    const timer = window.setInterval(refresh, 30000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const log = useRef<HTMLDivElement>(null);
  const shown = useRef(-1);
  // A new question scrolls to the bottom; once its results arrive, the log is
  // scrolled so the question sits at the top and the answer reads downward.
  useEffect(() => {
    const last = turns[turns.length - 1];
    if (!last) return;
    if (!last.found && !last.error) {
      latest.current?.scrollIntoView({ block: "nearest" });
      return;
    }
    if (shown.current === last.key || !log.current) return;
    shown.current = last.key;
    const article = log.current.querySelector<HTMLElement>(
      `[data-turn="${last.key}"]`,
    );
    if (article)
      log.current.scrollTo({
        top: article.offsetTop - 16,
        behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "auto"
          : "smooth",
      });
  }, [turns]);

  // Turns are addressed by key: a reply that lands after "새 질문 시작" finds nothing to change.
  function update(key: number, change: (turn: Turn) => Turn) {
    setTurns((current) =>
      current.map((turn) => (turn.key === key ? change(turn) : turn)),
    );
  }

  async function summarize(key: number, text: string, id: string) {
    update(key, (turn) => ({
      ...turn,
      selected: id,
      summaries: { ...turn.summaries, [id]: "loading" },
    }));
    let state: SummaryState;
    try {
      state = await api<Summary>("/knowledge/summary", {
        document_id: id,
        question: text,
      });
    } catch (error) {
      state = { error: (error as Error).message };
    }
    update(key, (turn) => ({
      ...turn,
      summaries: { ...turn.summaries, [id]: state },
    }));
  }

  function choose(turn: Turn, id: string) {
    const known = turn.summaries[id];
    if (known === undefined || (known !== "loading" && "error" in known))
      void summarize(turn.key, turn.question, id);
    else update(turn.key, (current) => ({ ...current, selected: id }));
  }

  async function ask(text: string) {
    const value = text.trim();
    if (pending || value.length < 2) return;
    const key = nextKey.current++;
    setPending(true);
    setQuestion("");
    setTurns((current) => [
      ...current,
      { key, question: value, summaries: {} },
    ]);
    try {
      const found = await api<Found>("/knowledge/ask", { question: value });
      update(key, (turn) => ({ ...turn, found }));
      const first = found.results[0];
      if (first) void summarize(key, value, first.document_id);
    } catch (error) {
      update(key, (turn) => ({ ...turn, error: (error as Error).message }));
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
          <h1 id="knowledge-heading">AI 자료 찾기</h1>
          <p>
            찾는 자료가 자료실에 있는지 확인하고, 어떤 내용인지 요약해 봅니다.
          </p>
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
        <section className="knowledge-chat" aria-label="자료 찾기 대화">
          <div className="knowledge-chat-header">
            <strong>자료에 대해 묻기</strong>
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
            ref={log}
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
                <p>자료 이름이나 주제를 넣어 물어보세요.</p>
                <div className="knowledge-examples" aria-label="예시 질문">
                  {examples.map((example) => (
                    <button
                      key={example}
                      type="button"
                      onClick={() => void ask(example)}
                    >
                      {example}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {turns.map((turn) => {
              const found = turn.found;
              const selected = found?.results.find(
                (result) => result.document_id === turn.selected,
              );
              const others =
                found?.results.filter(
                  (result) => result.document_id !== turn.selected,
                ) ?? [];
              return (
                <article
                  className="knowledge-turn"
                  key={turn.key}
                  data-turn={turn.key}
                >
                  <p className="knowledge-question">{turn.question}</p>
                  <div className="knowledge-reply">
                    <span className="knowledge-reply-icon">
                      <WorkspaceIcon name="knowledge" />
                    </span>
                    <div className="knowledge-reply-body">
                      {turn.error ? (
                        <p role="alert">{turn.error}</p>
                      ) : !found ? (
                        <p className="knowledge-reply-note">
                          열람할 수 있는 자료에서 찾는 중…
                        </p>
                      ) : found.status === "unclear" ? (
                        <p>
                          찾을 자료의 이름이나 주제를 함께 적어 주세요. 예:
                          ‘가을 축제 부스 신청 자료 있어?’
                        </p>
                      ) : found.status === "not_found" ? (
                        <>
                          <p className="knowledge-verdict">
                            ‘{found.terms.join(", ")}’에 관한 자료를 찾지
                            못했습니다.
                          </p>
                          {searchNote(found) && (
                            <p className="knowledge-reply-note">
                              {searchNote(found)}
                            </p>
                          )}
                          <p className="knowledge-reply-note">
                            지금 열람할 수 있는 자료만 찾습니다. 다른 단체의
                            자료나 다른 사람의 개인 보관 자료는 찾지 않습니다.
                          </p>
                          <button
                            type="button"
                            className="knowledge-text-action"
                            onClick={onOpenLibrary}
                          >
                            자료실에서 직접 찾기
                          </button>
                        </>
                      ) : (
                        <>
                          <p className="knowledge-verdict">
                            네, 관련 자료가 {found.total}건 있습니다.
                            {found.total > found.results.length &&
                              ` 가장 관련 있는 ${found.results.length}건을 보여 드립니다.`}
                          </p>
                          {searchNote(found) && (
                            <p className="knowledge-reply-note">
                              {searchNote(found)}
                            </p>
                          )}
                          {selected && (
                            <SummaryCard
                              result={selected}
                              state={turn.summaries[selected.document_id]}
                              onOpen={() =>
                                onOpenDocument(selected.document_id)
                              }
                              onRetry={() =>
                                void summarize(
                                  turn.key,
                                  turn.question,
                                  selected.document_id,
                                )
                              }
                            />
                          )}
                          {others.length > 0 && (
                            <section className="knowledge-others">
                              <h3>다른 관련 자료</h3>
                              <ul>
                                {others.map((result) => (
                                  <li key={result.document_id}>
                                    <div>
                                      <strong>{result.title}</strong>
                                      <small>{place(result)}</small>
                                      {result.snippets[0] && (
                                        <q>{result.snippets[0]}</q>
                                      )}
                                    </div>
                                    <button
                                      type="button"
                                      aria-label={`${result.title} 요약 보기`}
                                      onClick={() =>
                                        choose(turn, result.document_id)
                                      }
                                    >
                                      요약 보기
                                    </button>
                                  </li>
                                ))}
                              </ul>
                            </section>
                          )}
                        </>
                      )}
                    </div>
                  </div>
                </article>
              );
            })}
            <div ref={latest} />
          </div>
          <form className="knowledge-composer" onSubmit={submit}>
            <div>
              <input
                ref={input}
                aria-label="질문 입력"
                placeholder="예: 신입생 환영회 예산안 있어?"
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
              질문과 요약은 저장되지 않습니다. 개인정보는 입력하지 마세요.
            </small>
          </form>
        </section>

        <aside className="knowledge-sidebar" aria-label="찾는 범위와 요약 방식">
          <section className="knowledge-panel">
            <h2>찾는 범위</h2>
            <ul>
              <li>내가 지금 열람할 수 있는 자료실 파일</li>
              <li>내 개인 보관 자료(다른 사람 것은 제외)</li>
              <li>휴지통에 있는 자료는 찾지 않습니다</li>
              <li>영수증·개인정보 자료는 제목만 찾고 요약하지 않습니다</li>
            </ul>
          </section>
          <section className="knowledge-panel">
            <h2>요약 방식</h2>
            <p className="knowledge-model" data-ready={status?.ready === true}>
              {status === null
                ? "AI 연결 상태를 확인하는 중입니다."
                : !status.enabled
                  ? status.reason || "AI 요약이 꺼져 있습니다."
                  : status.mode === "api"
                    ? status.ready
                      ? `학교 LLM 서버의 ${status.model} 모델이 요약합니다.`
                      : status.available
                        ? `학교 LLM 서버에 ${status.model} 모델이 없습니다.`
                        : "학교 LLM 서버에 연결하지 못했습니다. 키와 서버 상태를 확인해 주세요."
                    : status.ready
                      ? `이 PC의 ${status.model} 모델이 요약합니다.`
                      : status.available
                        ? `Ollama에 ${status.model} 모델이 없습니다. ollama pull ${status.model}로 받아 주세요.`
                        : "Ollama가 실행 중이 아닙니다."}
            </p>
            <p>
              Gemma는 질문과 비슷한 말을 더해 찾고, 찾은 자료를 질문에 맞는
              순서로 정렬한 뒤 요약합니다. AI를 쓸 수 없을 때는 자료 본문에서
              질문과 관련된 문장을 골라 보여 줍니다.
              PDF·한글·Word·PowerPoint·텍스트 파일의 내용을 읽습니다.
            </p>
          </section>
        </aside>
      </div>
    </section>
  );
}
