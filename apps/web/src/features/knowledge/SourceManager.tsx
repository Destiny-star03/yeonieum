import { useState, type FormEvent } from "react";
import { api } from "../../shared/api";

const statuses = {
  unapproved: "미승인",
  revoked: "승인 취소",
  stale: "변경됨 · 재승인 필요",
  expired: "유효기간 종료",
  approved: "반영 완료",
};
type KnowledgeSource = {
  document_id: string;
  title: string;
  version: number;
  revision: number;
  status: keyof typeof statuses;
  valid_until: string | null;
  approval_id: string | null;
};
export type KnowledgeSources = { items: KnowledgeSource[]; demo: boolean };

export default function SourceManager({
  items,
  onRefresh,
}: {
  items: KnowledgeSource[];
  onRefresh: () => Promise<void>;
}) {
  const [selectedId, setSelectedId] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [validUntil, setValidUntil] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{
    text: string;
    error?: boolean;
  } | null>(null);
  const selected = items.find((item) => item.document_id === selectedId);

  async function update(operation: "approve" | "revoke") {
    if (!selected || busy) return;
    setBusy(true);
    setResult(null);
    try {
      await api(
        `/knowledge/sources/${encodeURIComponent(selected.document_id)}/${operation}`,
        operation === "approve"
          ? {
              expected_revision: selected.revision,
              excerpt,
              valid_until: validUntil,
              confirmed,
            }
          : { approval_id: selected.approval_id },
      );
      setResult({
        text:
          operation === "approve"
            ? "발췌문을 승인했습니다."
            : "자료 승인을 취소했습니다.",
      });
      setConfirmed(false);
      setExcerpt("");
      setValidUntil("");
      await onRefresh();
    } catch (error) {
      setResult({ text: (error as Error).message, error: true });
      await onRefresh();
    } finally {
      setBusy(false);
    }
  }

  function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void update("approve");
  }

  if (!items.length) {
    return (
      <details className="knowledge-panel knowledge-manager">
        <summary>AI 지식 자료 승인</summary>
        <p>열람과 관리가 가능한 공유 TXT 자료가 여기에 표시됩니다.</p>
      </details>
    );
  }
  return (
    <details className="knowledge-panel knowledge-manager">
      <summary>AI 지식 자료 승인</summary>
      <p>관리 범위의 공유 TXT 자료에서 답변에 사용할 문장을 지정합니다.</p>
      <form onSubmit={approve}>
        <label>
          자료 선택
          <select
            value={selectedId}
            disabled={busy}
            onChange={(event) => {
              setSelectedId(event.target.value);
              setExcerpt("");
              setValidUntil("");
              setConfirmed(false);
              setResult(null);
            }}
          >
            <option value="">자료를 선택하세요</option>
            {items.map((item) => (
              <option key={item.document_id} value={item.document_id}>
                {item.title} · v{item.version}
              </option>
            ))}
          </select>
        </label>
        {selected && (
          <>
            <div className="knowledge-source-state">
              <span>
                {statuses[selected.status]}
                {selected.valid_until ? ` · ${selected.valid_until}` : ""}
              </span>
              <a
                href={`/api/documents/${encodeURIComponent(selected.document_id)}/versions/${selected.version}/download`}
              >
                원본 받기
              </a>
            </div>
            <label>
              승인할 원문 발췌
              <textarea
                required
                minLength={12}
                maxLength={1200}
                rows={4}
                disabled={busy}
                value={excerpt}
                onChange={(event) => {
                  setExcerpt(event.target.value);
                  setConfirmed(false);
                }}
                placeholder="원본에서 문장이나 문단을 복사해 붙여넣으세요."
              />
            </label>
            <label>
              유효 종료일
              <input
                required
                type="date"
                disabled={busy}
                value={validUntil}
                onChange={(event) => setValidUntil(event.target.value)}
              />
            </label>
            <label className="knowledge-confirm">
              <input
                required
                type="checkbox"
                disabled={busy}
                checked={confirmed}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              개인정보·영수증·개별 지출 내용이 없는 일반 안내임을 확인했습니다.
            </label>
            <div className="knowledge-source-actions">
              <button type="submit" disabled={busy || !confirmed}>
                발췌문 승인
              </button>
              {selected.approval_id && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void update("revoke")}
                >
                  승인 취소
                </button>
              )}
            </div>
          </>
        )}
        {busy && <p role="status">변경 내용을 반영하는 중…</p>}
        {result && (
          <p role={result.error ? "alert" : "status"}>{result.text}</p>
        )}
      </form>
    </details>
  );
}
