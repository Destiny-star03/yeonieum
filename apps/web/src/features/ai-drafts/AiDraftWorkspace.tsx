import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../../shared/api";
import "./ai-drafts.css";

type Status = {
  enabled: boolean;
  available: boolean;
  model_ready: boolean;
  model: string;
  message: string;
  can_manage_templates: boolean;
};
type Template = {
  id: string;
  title: string;
  document_id: string;
  document_title: string;
  org_name: string;
  academic_year: number;
  filename: string;
  version: number;
  current_version: number;
  outdated: boolean;
  outline: string[];
  chunk_count: number;
  char_count: number;
  created_by_name: string;
};
type Candidate = {
  id: string;
  title: string;
  org_name: string;
  academic_year: number;
  category: string;
  filename: string;
  registered: boolean;
};
type DraftState = "queued" | "running" | "done" | "failed" | "canceled";
type DraftSummary = {
  id: string;
  title: string;
  status: DraftState;
  error: string;
  hidden: boolean;
  sources: { id: string; title: string; removed: boolean }[];
  model: string;
  queue_ahead: number;
  created_at: string;
  preview?: string;
};
type Draft = DraftSummary & {
  content: string;
  instructions: string;
  output: string;
};

const STATE_LABEL: Record<DraftState, string> = {
  queued: "대기 중",
  running: "작성 중",
  done: "완료",
  failed: "실패",
  canceled: "취소됨",
};
const active = (draft: DraftSummary | null) =>
  draft?.status === "queued" || draft?.status === "running";

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

export default function AiDraftWorkspace({ isAdmin }: { isAdmin: boolean }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [drafts, setDrafts] = useState<DraftSummary[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [current, setCurrent] = useState<Draft | null>(null);
  const [text, setText] = useState("");
  const [candidate, setCandidate] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [nextTemplates, nextDrafts, nextCandidates] = await Promise.all([
      api<{ items: Template[] }>("/ai/templates"),
      api<{ items: DraftSummary[] }>("/ai/drafts"),
      isAdmin
        ? api<{ items: Candidate[] }>("/ai/template-candidates")
        : Promise.resolve({ items: [] as Candidate[] }),
    ]);
    setTemplates(nextTemplates.items);
    setDrafts(nextDrafts.items);
    setCandidates(nextCandidates.items);
    setSelected((ids) =>
      ids.filter((id) => nextTemplates.items.some((t) => t.id === id)),
    );
  }, [isAdmin]);

  useEffect(() => {
    refresh().catch((e: Error) => setError(e.message));
    // The worker check can take a moment when Ollama is not running; load it separately.
    api<Status>("/ai/status")
      .then(setStatus)
      .catch((e: Error) => setError(e.message));
  }, [refresh]);

  const currentId = current?.id;
  const polling = active(current);
  useEffect(() => {
    if (!currentId || !polling) return;
    const timer = window.setInterval(async () => {
      try {
        const next = await api<Draft>(`/ai/drafts/${currentId}`);
        setCurrent(next);
        setText(next.output);
        if (!active(next))
          setDrafts((await api<{ items: DraftSummary[] }>("/ai/drafts")).items);
      } catch (e) {
        setError((e as Error).message);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [currentId, polling]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function learn(documentId: string) {
    const post = (mask: boolean) =>
      fetch("/api/ai/templates", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ document_id: documentId, mask_personal: mask }),
      });
    return run(async () => {
      let response = await post(false);
      let value = await response.json().catch(() => ({}));
      const detail = value.detail;
      if (response.status === 422 && detail?.code === "personal_data") {
        const ok = window.confirm(
          `${detail.message}\n\n${detail.findings.join(", ")}을(를) [연락처]·[이메일]처럼 가린 뒤 학습할까요? 원본 파일은 바뀌지 않습니다.`,
        );
        if (!ok) return;
        response = await post(true);
        value = await response.json().catch(() => ({}));
      }
      if (!response.ok)
        throw new Error(
          typeof value.detail === "string"
            ? value.detail
            : "양식을 학습하지 못했습니다.",
        );
      const template = value as Template;
      setNotice(
        `‘${template.title}’ 양식을 학습했습니다. 제목 ${template.outline.length}개, 조각 ${template.chunk_count}개를 검색용으로 저장했습니다.`,
      );
      setCandidate("");
      await refresh();
    });
  }

  function remove(template: Template) {
    if (!window.confirm(`‘${template.title}’ 양식 학습을 해제할까요?`)) return;
    return run(async () => {
      await api(`/ai/templates/${template.id}/remove`, {});
      setNotice("양식 학습을 해제했습니다. 이미 만든 초안은 그대로 남습니다.");
      await refresh();
    });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    return run(async () => {
      const draft = await api<Draft>("/ai/drafts", {
        title: String(form.get("title") || ""),
        content: String(form.get("content") || ""),
        instructions: String(form.get("instructions") || ""),
        template_ids: selected,
      });
      setCurrent(draft);
      setText("");
      setDrafts((items) => [draft, ...items]);
    });
  }

  function open(id: string) {
    return run(async () => {
      const draft = await api<Draft>(`/ai/drafts/${id}`);
      setCurrent(draft);
      setText(draft.output);
    });
  }

  function cancel() {
    if (!current) return;
    return run(async () => {
      setCurrent(await api<Draft>(`/ai/drafts/${current.id}/cancel`, {}));
      await refresh();
    });
  }

  function discard(id: string) {
    if (!window.confirm("이 작성 기록을 삭제할까요?")) return;
    return run(async () => {
      await api(`/ai/drafts/${id}/delete`, {});
      if (current?.id === id) {
        setCurrent(null);
        setText("");
      }
      await refresh();
    });
  }

  function exportWord() {
    if (!current) return;
    return run(async () => {
      const response = await fetch("/api/ai/export", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: current.title, text }),
      });
      if (!response.ok) throw new Error("Word 파일을 만들지 못했습니다.");
      save(await response.blob(), `${current.title}.docx`);
    });
  }

  const ready = Boolean(
    status?.enabled && status.available && status.model_ready,
  );
  const toggle = (id: string) =>
    setSelected((ids) =>
      ids.includes(id)
        ? ids.filter((x) => x !== id)
        : ids.length >= 3
          ? ids
          : [...ids, id],
    );

  return (
    <div className="ai-page">
      <section className="panel">
        <div className="ai-status-row">
          <div>
            <h2>Gemma 4 작업기</h2>
            <p className="muted">
              선생님이 승인해 학습시킨 양식의 구조와 문체를 찾아 참고하고,
              입력한 내용으로 새 문서 초안을 만듭니다. 모델을 다시 훈련하지
              않으며, 처리는 이 PC의 Gemma 4에서만 이루어집니다.
            </p>
          </div>
          {status && (
            <span className={`ai-model ${ready ? "is-ready" : ""}`}>
              <i />
              {ready
                ? `Gemma 4 연결됨 · ${status.model}`
                : status.enabled
                  ? "AI 작업기 확인 필요"
                  : "AI 작성 꺼짐"}
            </span>
          )}
        </div>
        {status && !ready && (
          <div className="ai-setup">
            {!status.enabled ? (
              <p>{status.message}</p>
            ) : !status.available ? (
              <p>
                이 PC에서 Ollama가 실행 중이 아닙니다. Ollama를 설치·실행한 뒤
                터미널에서 <code>ollama pull {status.model}</code>로 모델을 받아
                주세요.
              </p>
            ) : (
              <p>
                Ollama는 실행 중이지만 <strong>{status.model}</strong> 모델이
                없습니다. 터미널에서 <code>ollama pull {status.model}</code>을
                실행해 주세요.
              </p>
            )}
          </div>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {notice && (
          <p className="success" role="status">
            {notice}
          </p>
        )}
      </section>

      {isAdmin && (
        <section className="panel">
          <h2>양식 학습 승인</h2>
          <p className="muted">
            자료실 담당 범위에 있는 자료 중 PDF·한글·Word·PowerPoint·텍스트
            파일을 양식으로 학습시킵니다. 전화번호·이메일·학번 같은 개인정보가
            보이면 학습하지 않습니다. 원본을 열람할 수 있는 사람만 이 양식을
            사용할 수 있습니다.
          </p>
          <div className="ai-learn">
            <label>
              학습할 자료
              <select
                value={candidate}
                onChange={(e) => setCandidate(e.target.value)}
              >
                <option value="">선택</option>
                {candidates.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.academic_year} · {c.org_name} · {c.title} ({c.filename})
                    {c.registered ? " · 학습됨" : ""}
                  </option>
                ))}
              </select>
            </label>
            <button
              className="primary"
              disabled={!candidate || busy}
              onClick={() => learn(candidate)}
            >
              양식 학습
            </button>
          </div>
          {!candidates.length && (
            <p className="muted">
              표시할 자료가 없습니다. 자료실에 양식 파일을 먼저 올려 주세요.
            </p>
          )}
        </section>
      )}

      <section className="panel">
        <div className="section-heading">
          <h2>
            학습된 양식 <span className="count">{templates.length}</span>
          </h2>
          <small className="muted">최대 3개까지 골라 참고합니다</small>
        </div>
        {!templates.length && (
          <p className="muted">
            아직 사용할 수 있는 양식이 없습니다. 담당 선생님이 양식을 학습시키면
            여기에 표시됩니다.
          </p>
        )}
        <div className="ai-templates">
          {templates.map((t) => (
            <article
              key={t.id}
              className={selected.includes(t.id) ? "is-selected" : ""}
            >
              <label className="ai-template-pick">
                <input
                  type="checkbox"
                  checked={selected.includes(t.id)}
                  onChange={() => toggle(t.id)}
                />
                <strong>{t.title}</strong>
              </label>
              <small>
                {t.academic_year} · {t.org_name} · {t.filename} · v{t.version}
              </small>
              {t.outdated && (
                <span className="pill ai-outdated">
                  원본이 v{t.current_version}로 바뀌었습니다
                </span>
              )}
              <details>
                <summary>구조 {t.outline.length}개 항목</summary>
                <ol>
                  {t.outline.map((line, index) => (
                    <li key={index}>{line}</li>
                  ))}
                </ol>
                {!t.outline.length && (
                  <p className="muted">제목 구분 없이 본문으로 학습했습니다.</p>
                )}
              </details>
              {isAdmin && (
                <div className="ai-template-actions">
                  <button disabled={busy} onClick={() => learn(t.document_id)}>
                    다시 학습
                  </button>
                  <button disabled={busy} onClick={() => remove(t)}>
                    학습 해제
                  </button>
                </div>
              )}
            </article>
          ))}
        </div>
      </section>

      <div className="ai-columns">
        <section className="panel">
          <h2>새 초안 작성</h2>
          <form className="ai-form" onSubmit={submit}>
            <label>
              문서 제목
              <input
                name="title"
                maxLength={120}
                required
                placeholder="예: 2026학년도 2학기 정기총회 자료"
              />
            </label>
            <label>
              입력 내용
              <textarea
                name="content"
                rows={9}
                maxLength={6000}
                required
                placeholder={
                  "문서에 들어갈 사실을 적어 주세요.\n예: 일시 12월 18일 오후 6시, 장소 가상 강의실\n안건 1) 2학기 결산 보고 2) 차기 임원 선출"
                }
              />
            </label>
            <label>
              <span>
                추가 요청 <small className="muted">(선택)</small>
              </span>
              <input
                name="instructions"
                maxLength={1000}
                placeholder="예: 안건마다 표로 정리해 줘"
              />
            </label>
            <button
              className="primary"
              disabled={busy || !selected.length || !ready}
            >
              {selected.length
                ? `AI 초안 작성 (양식 ${selected.length}개)`
                : "양식을 먼저 골라 주세요"}
            </button>
          </form>
        </section>

        <section className="panel ai-result">
          <div className="section-heading">
            <h2>초안</h2>
            {current && (
              <span className={`pill ai-state is-${current.status}`}>
                {STATE_LABEL[current.status]}
                {current.status === "queued" && current.queue_ahead
                  ? ` · 앞 ${current.queue_ahead}건`
                  : ""}
              </span>
            )}
          </div>
          {!current && (
            <p className="muted">
              양식을 고르고 내용을 입력하면 이곳에 초안이 실시간으로 작성됩니다.
            </p>
          )}
          {current && (
            <>
              <p className="muted">
                {current.title} · 참고 양식:{" "}
                {current.sources.map((s) => s.title).join(", ") || "없음"}
              </p>
              {current.hidden && (
                <p className="error">
                  참고한 양식의 원본을 지금은 열람할 수 없어 초안을 숨겼습니다.
                </p>
              )}
              {current.error && <p className="error">{current.error}</p>}
              <textarea
                className="ai-output"
                aria-label="AI 초안"
                value={text}
                readOnly={active(current)}
                onChange={(e) => setText(e.target.value)}
                placeholder={
                  active(current) ? "Gemma 4가 작성하고 있습니다…" : ""
                }
              />
              <p className="muted">
                AI 초안입니다. <strong>[확인 필요]</strong> 표시와
                날짜·금액·이름을 반드시 검토한 뒤 사용해 주세요.
              </p>
              <div className="ai-result-actions">
                {active(current) ? (
                  <button onClick={cancel} disabled={busy}>
                    작성 취소
                  </button>
                ) : (
                  <>
                    <button
                      disabled={!text}
                      onClick={() =>
                        navigator.clipboard
                          .writeText(text)
                          .then(() => setNotice("초안을 복사했습니다."))
                      }
                    >
                      복사
                    </button>
                    <button
                      disabled={!text}
                      onClick={() =>
                        save(
                          new Blob([text], {
                            type: "text/plain;charset=utf-8",
                          }),
                          `${current.title}.txt`,
                        )
                      }
                    >
                      텍스트로 저장
                    </button>
                    <button
                      className="primary"
                      disabled={!text || busy}
                      onClick={exportWord}
                    >
                      Word(.docx)로 저장
                    </button>
                  </>
                )}
              </div>
            </>
          )}
        </section>
      </div>

      <section className="panel">
        <h2>최근 작성</h2>
        {!drafts.length && (
          <p className="muted">아직 작성한 초안이 없습니다.</p>
        )}
        <ul className="ai-history">
          {drafts.map((d) => (
            <li key={d.id} className={current?.id === d.id ? "is-current" : ""}>
              <button className="ai-history-open" onClick={() => open(d.id)}>
                <strong>{d.title}</strong>
                <small>
                  {STATE_LABEL[d.status]} ·{" "}
                  {new Date(d.created_at).toLocaleString("ko-KR")}
                </small>
              </button>
              <button
                aria-label={`${d.title} 삭제`}
                disabled={busy}
                onClick={() => discard(d.id)}
              >
                삭제
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
