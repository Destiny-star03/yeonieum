import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { api } from "../../shared/api";
import FileTypeBadge from "../documents/FileTypeBadge";
import "./handovers.css";

type User = { id: string; name: string; is_admin?: number };
type Item = {
  id: string;
  kind: "task" | "document" | "settlement";
  reference_id: string | null;
  title: string;
  required: number;
  checked_at: string | null;
  file: {
    version: number | null;
    filename: string | null;
    size: number | null;
    available: boolean;
    in_library: boolean;
  } | null;
};
type Letter = {
  id: string;
  org_id: string;
  org_name: string;
  title: string;
  message: string;
  from_user_id: string;
  from_name: string;
  to_user_id: string;
  to_name: string;
  created_at: string;
  read_at: string | null;
  completed_at: string | null;
  revision: number;
  checked: number;
  items: Item[];
};
type Mailbox = {
  inbox: Letter[];
  sent: Letter[];
  others: Letter[];
  unread: number;
};
type Person = { id: string; name: string };
type Options = {
  organizations: {
    id: string;
    name: string;
    choose_sender: boolean;
    can_send: boolean;
  }[];
  people: Record<string, Person[]>;
  senders: Record<string, Person[]>;
};
type Attachable = {
  id: string;
  title: string;
  filename: string;
  academic_year: number;
  folder: string | null;
};
type Box = "inbox" | "sent" | "others";

const boxes: { id: Box; label: string }[] = [
  { id: "inbox", label: "받은 인수인계" },
  { id: "sent", label: "보낸 인수인계" },
  { id: "others", label: "단체 전체" },
];

function shortDate(value: string) {
  const date = new Date(value);
  return `${date.getMonth() + 1}.${String(date.getDate()).padStart(2, "0")}`;
}

function longDate(value: string) {
  return new Date(value).toLocaleString("ko-KR", {
    year: "numeric",
    month: "long",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function progress(letter: Letter) {
  if (letter.completed_at) return "인수 완료";
  return `확인 ${letter.checked}/${letter.items.length}`;
}

function Compose({
  user,
  options,
  busy,
  onCancel,
  onSend,
}: {
  user: User;
  options: Options;
  busy: boolean;
  onCancel: () => void;
  onSend: (body: unknown) => Promise<void>;
}) {
  const orgs = options.organizations.filter((org) => org.can_send);
  const [org, setOrg] = useState(orgs[0]?.id ?? "");
  const current = orgs.find((item) => item.id === org);
  const senders = options.senders[org] ?? [];
  const [sender, setSender] = useState(user.id);
  const from = current?.choose_sender ? sender : user.id;
  const recipients = (options.people[org] ?? []).filter(
    (person) => person.id !== from,
  );
  const [to, setTo] = useState("");
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [documents, setDocuments] = useState<Attachable[]>([]);
  const [library, setLibrary] = useState<Attachable[] | null>(null);
  const [picking, setPicking] = useState(false);
  const [search, setSearch] = useState("");
  const [tasks, setTasks] = useState<{ title: string; required: boolean }[]>(
    [],
  );
  const [task, setTask] = useState("");
  const [problem, setProblem] = useState("");

  // The mailbox refreshes its options now and then; only a change of organization may
  // clear what the user has picked. Reading the latest senders through a ref keeps a mere
  // refresh from resetting the recipient while they are still typing.
  const senderOptions = useRef(options.senders);
  senderOptions.current = options.senders;
  useEffect(() => {
    if (!org) return;
    let alive = true;
    const choices = senderOptions.current[org] ?? [];
    setLibrary(null);
    setDocuments([]);
    setTo("");
    setSender(
      choices.some((person) => person.id === user.id)
        ? user.id
        : (choices[0]?.id ?? ""),
    );
    api<{ documents: Attachable[] }>(
      `/handovers/reference-options?org_id=${encodeURIComponent(org)}`,
    )
      .then((value) => alive && setLibrary(value.documents))
      .catch((error) => alive && setProblem((error as Error).message));
    return () => {
      alive = false;
    };
  }, [org, user.id]);

  const shown = useMemo(() => {
    const words = search.trim().toLowerCase();
    return (library ?? []).filter(
      (document) =>
        !words ||
        `${document.title} ${document.filename} ${document.folder ?? ""}`
          .toLowerCase()
          .includes(words),
    );
  }, [library, search]);

  function toggle(document: Attachable) {
    setDocuments((current) =>
      current.some((item) => item.id === document.id)
        ? current.filter((item) => item.id !== document.id)
        : [...current, document],
    );
  }

  function addTask() {
    const value = task.trim();
    if (value.length < 2) return;
    setTasks((current) => [...current, { title: value, required: true }]);
    setTask("");
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setProblem("");
    if (!documents.length && !tasks.length) {
      setProblem("전달할 자료나 할 일을 하나 이상 넣어 주세요.");
      return;
    }
    await onSend({
      org_id: org,
      from_user_id: from,
      to_user_id: to,
      title,
      message,
      documents: documents.map((document) => document.id),
      tasks,
    });
  }

  if (!orgs.length)
    return (
      <div className="handover-reader-empty">
        <p>인수인계를 보낼 수 있는 단체가 없습니다.</p>
        <p className="muted">
          단체의 현재 담당자나 담당 선생님이 인수인계를 보낼 수 있습니다.
        </p>
      </div>
    );

  return (
    <form
      className="handover-compose"
      aria-label="새 인수인계"
      onSubmit={submit}
    >
      <h2>새 인수인계</h2>
      <div className="handover-compose-fields">
        {orgs.length > 1 && (
          <label>
            단체
            <select value={org} onChange={(e) => setOrg(e.target.value)}>
              {orgs.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {current?.choose_sender ? (
          <label>
            보내는 사람
            <select
              value={sender}
              onChange={(e) => setSender(e.target.value)}
              required
            >
              {senders.map((person) => (
                <option key={person.id} value={person.id}>
                  {person.name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label>
          받는 사람
          <select value={to} onChange={(e) => setTo(e.target.value)} required>
            <option value="">선택</option>
            {recipients.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </select>
        </label>
        <label className="wide">
          제목
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            minLength={2}
            maxLength={180}
            placeholder="예: 2026년 하반기 행사 업무 인수인계"
            required
          />
        </label>
        <label className="wide">
          내용
          <textarea
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            maxLength={5000}
            rows={6}
            placeholder="후임에게 전할 내용을 적어 주세요. 진행 중인 일, 연락할 곳, 주의할 점 등"
          />
        </label>
      </div>

      <section className="handover-attach" aria-label="첨부 자료">
        <div className="handover-attach-head">
          <h3>첨부 자료 {documents.length > 0 && `${documents.length}개`}</h3>
          <button
            type="button"
            aria-expanded={picking}
            onClick={() => setPicking((open) => !open)}
          >
            {picking ? "자료 선택 닫기" : "자료실에서 첨부"}
          </button>
        </div>
        {documents.length > 0 && (
          <ul className="handover-chips">
            {documents.map((document) => (
              <li key={document.id}>
                <FileTypeBadge filename={document.filename} />
                <span>{document.title}</span>
                <button
                  type="button"
                  aria-label={`${document.title} 첨부 빼기`}
                  onClick={() => toggle(document)}
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}
        {picking && (
          <div className="handover-picker">
            <input
              type="search"
              aria-label="첨부할 자료 검색"
              placeholder="자료 이름·폴더로 찾기"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {library === null ? (
              <p className="muted">자료 목록을 불러오는 중…</p>
            ) : shown.length === 0 ? (
              <p className="muted">
                {library.length
                  ? "검색과 맞는 자료가 없습니다."
                  : "첨부할 수 있는 공유 자료가 없습니다. 개인 보관 자료는 첨부할 수 없습니다."}
              </p>
            ) : (
              <ul>
                {shown.map((document) => (
                  <li key={document.id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={documents.some(
                          (item) => item.id === document.id,
                        )}
                        onChange={() => toggle(document)}
                      />
                      <FileTypeBadge filename={document.filename} />
                      <span>
                        <strong>{document.title}</strong>
                        <small>
                          {document.academic_year}학년도
                          {document.folder ? ` · ${document.folder}` : ""}
                        </small>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      <section className="handover-attach" aria-label="할 일">
        <h3>확인할 일</h3>
        {tasks.length > 0 && (
          <ul className="handover-task-list">
            {tasks.map((item, index) => (
              <li key={index}>
                <span>{item.title}</span>
                <label>
                  <input
                    type="checkbox"
                    checked={item.required}
                    onChange={() =>
                      setTasks((current) =>
                        current.map((entry, i) =>
                          i === index
                            ? { ...entry, required: !entry.required }
                            : entry,
                        ),
                      )
                    }
                  />
                  필수
                </label>
                <button
                  type="button"
                  aria-label={`${item.title} 빼기`}
                  onClick={() =>
                    setTasks((current) => current.filter((_, i) => i !== index))
                  }
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="handover-task-add">
          <input
            aria-label="할 일 입력"
            value={task}
            maxLength={250}
            placeholder="예: 협력 업체 연락처 정리해서 넘기기"
            onChange={(e) => setTask(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                addTask();
              }
            }}
          />
          <button type="button" onClick={addTask}>
            추가
          </button>
        </div>
      </section>

      {problem && (
        <p className="error" role="alert">
          {problem}
        </p>
      )}
      <div className="handover-compose-actions">
        <button type="button" onClick={onCancel} disabled={busy}>
          취소
        </button>
        <button className="primary" disabled={busy || !to}>
          보내기
        </button>
      </div>
    </form>
  );
}

function LetterView({
  user,
  letter,
  busy,
  onBack,
  onCheck,
  onComplete,
  onOpenDocument,
}: {
  user: User;
  letter: Letter;
  busy: boolean;
  onBack: () => void;
  onCheck: (item: Item) => void;
  onComplete: () => void;
  onOpenDocument: (id: string) => void;
}) {
  const receiving = letter.to_user_id === user.id && !letter.completed_at;
  const files = letter.items.filter((item) => item.kind === "document");
  const tasks = letter.items.filter((item) => item.kind !== "document");
  const remaining = letter.items.filter(
    (item) => item.required && !item.checked_at,
  ).length;

  function check(item: Item) {
    if (item.checked_at)
      return (
        <span className="handover-checked">
          확인함 {shortDate(item.checked_at)}
        </span>
      );
    if (!receiving) return <span className="handover-pending">확인 전</span>;
    return (
      <button
        type="button"
        disabled={busy}
        aria-label={`${item.title} 확인`}
        onClick={() => onCheck(item)}
      >
        확인
      </button>
    );
  }

  return (
    <article className="handover-letter" aria-label={letter.title}>
      <button type="button" className="handover-back" onClick={onBack}>
        목록으로
      </button>
      <header>
        <h2>{letter.title}</h2>
        <p className="handover-route">
          <strong>{letter.from_name}</strong>
          <span aria-hidden="true">→</span>
          <span className="sr-only">에게서</span>
          <strong>{letter.to_name}</strong>
        </p>
        <p className="muted">
          {letter.org_name} · {longDate(letter.created_at)}
        </p>
        <p
          className={`handover-status ${letter.completed_at ? "is-done" : ""}`}
        >
          {letter.completed_at
            ? `인수 완료 · ${longDate(letter.completed_at)}`
            : `확인 ${letter.checked}/${letter.items.length}`}
        </p>
      </header>
      {letter.message && (
        <div className="handover-message">{letter.message}</div>
      )}
      {files.length > 0 && (
        <section aria-label="첨부 자료">
          <h3>첨부 자료 {files.length}개</h3>
          <ul className="handover-items">
            {files.map((item) => (
              <li key={item.id}>
                <FileTypeBadge filename={item.file?.filename || item.title} />
                <span className="handover-item-text">
                  <strong>{item.title}</strong>
                  <small>
                    {item.file?.available
                      ? `${item.file.filename} · v${item.file.version}`
                      : "영구 삭제되어 받을 수 없는 자료"}
                  </small>
                </span>
                <span className="handover-item-actions">
                  {item.file?.available && (
                    <a
                      href={`/api/handovers/${encodeURIComponent(letter.id)}/items/${encodeURIComponent(item.id)}/file`}
                      aria-label={`${item.title} 내려받기`}
                    >
                      내려받기
                    </a>
                  )}
                  {item.file?.in_library && item.reference_id && (
                    <button
                      type="button"
                      className="handover-link"
                      onClick={() => onOpenDocument(item.reference_id!)}
                    >
                      자료실에서 보기
                    </button>
                  )}
                  {check(item)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {tasks.length > 0 && (
        <section aria-label="확인할 일">
          <h3>확인할 일 {tasks.length}개</h3>
          <ul className="handover-items">
            {tasks.map((item) => (
              <li key={item.id}>
                <span className="handover-item-text">
                  <strong>{item.title}</strong>
                  <small>
                    {item.kind === "settlement"
                      ? "확정 정산"
                      : item.required
                        ? "필수"
                        : "선택"}
                  </small>
                </span>
                <span className="handover-item-actions">{check(item)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {receiving && (
        <footer className="handover-letter-footer">
          <p className="muted">
            {remaining
              ? `필수 항목 ${remaining}개를 확인하면 인수를 완료할 수 있습니다.`
              : "모든 필수 항목을 확인했습니다."}
          </p>
          <button
            type="button"
            className="primary"
            disabled={busy || remaining > 0}
            onClick={onComplete}
          >
            인수인계 완료
          </button>
        </footer>
      )}
    </article>
  );
}

export default function HandoverWorkspace({
  user,
  onOpenDocument,
  onUnreadChange,
}: {
  user: User;
  onOpenDocument: (id: string) => void;
  onUnreadChange: (count: number) => void;
}) {
  const [mail, setMail] = useState<Mailbox | null>(null);
  const [options, setOptions] = useState<Options | null>(null);
  const [box, setBox] = useState<Box>("inbox");
  const [selected, setSelected] = useState("");
  const [composing, setComposing] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const reader = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    const [nextMail, nextOptions] = await Promise.all([
      api<Mailbox>("/handovers/mailbox"),
      api<Options>("/handovers/options"),
    ]);
    setMail(nextMail);
    setOptions(nextOptions);
    onUnreadChange(nextMail.unread);
    return nextMail;
  }, [onUnreadChange]);

  useEffect(() => {
    refresh().catch((e) => setError((e as Error).message));
  }, [refresh]);

  const letters = mail?.[box] ?? [];
  const letter = mail
    ? [...mail.inbox, ...mail.sent, ...mail.others].find(
        (item) => item.id === selected,
      )
    : undefined;
  const oversees =
    Boolean(user.is_admin) ||
    Boolean(options?.organizations.some((org) => org.choose_sender));

  function show() {
    // On a narrow screen the reader sits below the list.
    requestAnimationFrame(() =>
      reader.current?.scrollIntoView({ block: "start", behavior: "smooth" }),
    );
  }

  async function perform(action: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      await refresh();
      setNotice(message);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function open(item: Letter) {
    setComposing(false);
    setSelected(item.id);
    setNotice("");
    show();
    if (item.to_user_id === user.id && !item.read_at) {
      try {
        await api(`/handovers/${encodeURIComponent(item.id)}/read`, {});
        await refresh();
      } catch (e) {
        setError((e as Error).message);
      }
    }
  }

  async function send(body: unknown) {
    await perform(async () => {
      const saved = await api<{ id: string }>("/handovers/send", body);
      setComposing(false);
      setBox("sent");
      setSelected(saved.id);
    }, "인수인계를 보냈습니다.");
  }

  return (
    <div className="handover-mail">
      <nav className="handover-boxes" aria-label="인수인계 보관함">
        <button
          type="button"
          className="primary"
          onClick={() => {
            setComposing(true);
            setSelected("");
            setNotice("");
            show();
          }}
        >
          새 인수인계 쓰기
        </button>
        {boxes
          .filter((item) => item.id !== "others" || oversees)
          .map((item) => (
            <button
              key={item.id}
              type="button"
              aria-current={box === item.id ? "true" : undefined}
              onClick={() => {
                setBox(item.id);
                setSelected("");
              }}
            >
              <span>{item.label}</span>
              {item.id === "inbox" && mail?.unread ? (
                <small aria-label={`읽지 않은 인수인계 ${mail.unread}개`}>
                  {mail.unread}
                </small>
              ) : (
                <small className="is-total">
                  {mail ? mail[item.id].length : ""}
                </small>
              )}
            </button>
          ))}
      </nav>

      <section
        className="handover-list-pane"
        aria-label={`${boxes.find((item) => item.id === box)?.label} 목록`}
      >
        {mail === null ? (
          <p className="empty">불러오는 중…</p>
        ) : letters.length === 0 ? (
          <p className="empty">
            {box === "inbox"
              ? "받은 인수인계가 없습니다."
              : box === "sent"
                ? "보낸 인수인계가 없습니다."
                : "다른 담당자 사이의 인수인계가 없습니다."}
          </p>
        ) : (
          <ul>
            {letters.map((item) => {
              const unread = item.to_user_id === user.id && !item.read_at;
              const files = item.items.filter(
                (entry) => entry.kind === "document",
              ).length;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    aria-current={selected === item.id ? "true" : undefined}
                    className={unread ? "is-unread" : undefined}
                    onClick={() => void open(item)}
                  >
                    <span className="handover-row-top">
                      <strong>
                        {box === "inbox"
                          ? item.from_name
                          : box === "sent"
                            ? `받는 사람 ${item.to_name}`
                            : `${item.from_name} → ${item.to_name}`}
                      </strong>
                      <time dateTime={item.created_at}>
                        {shortDate(item.created_at)}
                      </time>
                    </span>
                    <span className="handover-row-title">
                      {unread && <span className="sr-only">읽지 않음 </span>}
                      {item.title}
                    </span>
                    <small>
                      {item.org_name}
                      {files > 0 && ` · 첨부 ${files}`}
                      {` · ${progress(item)}`}
                    </small>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <div className="handover-reader" ref={reader}>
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
        {composing && options ? (
          <Compose
            user={user}
            options={options}
            busy={busy}
            onCancel={() => setComposing(false)}
            onSend={send}
          />
        ) : letter ? (
          <LetterView
            user={user}
            letter={letter}
            busy={busy}
            onBack={() => setSelected("")}
            onOpenDocument={onOpenDocument}
            onCheck={(item) =>
              void perform(
                () =>
                  api(`/handovers/${letter.id}/items/${item.id}/check`, {
                    expected_revision: letter.revision,
                  }),
                "확인했습니다.",
              )
            }
            onComplete={() =>
              void perform(
                () =>
                  api(`/handovers/${letter.id}/complete`, {
                    expected_revision: letter.revision,
                  }),
                "인수인계를 완료했습니다.",
              )
            }
          />
        ) : (
          <div className="handover-reader-empty">
            <p>읽을 인수인계를 고르거나 새로 써 보세요.</p>
            <p className="muted">
              받는 사람, 전달할 자료와 확인할 일을 넣어 보내면 받은 사람이
              자료를 내려받아 확인하고 인수를 완료합니다.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
