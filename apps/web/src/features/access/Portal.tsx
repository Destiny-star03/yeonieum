import WorkspaceShell from "../workspace/WorkspaceShell";
import type { NotificationTarget } from "../notifications/NotificationBell";
import DocumentLibrary from "../documents/DocumentLibrary";
import BudgetWorkspace from "../budgets/BudgetWorkspace";
import HandoverWorkspace from "../handovers/HandoverWorkspace";
import KnowledgeWorkspace from "../knowledge/KnowledgeWorkspace";
import {
  formatDate as date,
  seoulYear,
  inclusiveEndInstant,
  lastIncludedInstant,
} from "../../shared/tenure";
import { SandboxAccess, SignupManagement } from "./SandboxAccess";
import OrganizationManagement from "../organizations/OrganizationManagement";
import RemovePersonDialog from "./RemovePersonDialog";
import { formatPhone } from "./phone";
import Dashboard from "../dashboard/Dashboard";
import Brand from "../../shared/Brand";
import LoginBackdrop from "./LoginBackdrop";
import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  api,
  type Assignment,
  type Person,
  type Workspace,
} from "../../shared/api";

type Audit = {
  id: string;
  actor_id: string;
  action: string;
  target_id: string;
  org_id: string;
  at: string;
  detail: Record<string, unknown>;
};
const labels: Record<string, string> = {
  "role.granted": "역할 부여",
  "role.revoked": "역할 회수",
  "role.dependency-ended": "연결 자격 종료",
  "user.registered": "담당자 등록",
  "user.removed": "담당자 제거",
  "user.restored": "담당자 복구",
  "invitation.accepted": "초대 인증 완료(로컬)",
  "invitation.reissued": "초대 재발급(로컬)",
  "organization.created": "단체 추가",
  "organization.removed": "단체 삭제",
  "organization.restored": "단체 복원",
  "calendar.created": "일정 등록",
  "calendar.updated": "일정 수정",
  "calendar.removed": "일정 삭제",
  "unit.created": "하위 조직 등록",
  "unit.removed": "하위 조직 삭제",
  "unit.restored": "하위 조직 복원",
  "unit.converted-to-class": "반 소속 구조 변경",
  "role_type.created": "역할 종류 추가",
  "role_type.removed": "역할 종류 삭제",
  "role_type.restored": "역할 종류 복원",
  "document.version-added": "자료 파일·버전 등록",
  "document.metadata-updated": "자료 분류·공유 변경",
  "document.trashed": "자료 휴지통 이동",
  "document.restored": "자료 복원",
  "document.version-restored": "자료 과거 버전 복원",
  "document.download-authorized": "자료 다운로드 허용",
  "document.staff-scope-changed": "선생님 자료 관리 범위 변경",
  "finance.grant-changed": "회계 업무 권한 변경",
  "finance.annual-changed": "연간 예산 변경",
  "finance.event-changed": "행사 배정 변경",
  "finance.expense-created": "실제 지출 기록",
  "finance.expense-corrected": "지출 정정",
  "finance.expense-reviewed": "개별 지출 검토",
  "finance.exception-reviewed": "초과분 처리",
  "finance.evidence-added": "민감 증빙 등록",
  "finance.evidence-preview-authorized": "민감 증빙 미리보기 허용",
  "finance.evidence-download-authorized": "민감 증빙 다운로드 허용",
  "finance.settled": "전체 정산 확정",
  "handover.created": "인수인계 생성",
  "handover.item-added": "인계 항목 추가",
  "handover.item-checked": "인수 확인",
  "handover.completed": "인수인계 완료",
};
export default function Portal() {
  const [direct, setDirect] = useState(false);
  const [sandbox, setSandbox] = useState<boolean | null>(null);
  const [user, setUser] = useState<Person | null>(null),
    [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [loading, setLoading] = useState(true),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [tab, setTab] = useState(() =>
      new URLSearchParams(window.location.search).has("expense")
        ? "budgets"
        : "overview",
    ),
    [search, setSearch] = useState(""),
    [role, setRole] = useState("");
  const [showAllPeople, setShowAllPeople] = useState(false);
  const [sectionNavigation, setSectionNavigation] =
    useState<HTMLDivElement | null>(null);
  const [notification, setNotification] = useState<NotificationTarget | null>(
    null,
  );
  const [scopeId, setScopeId] = useState("");
  // Received handovers not opened yet, for the sidebar badge.
  const [handoverUnread, setHandoverUnread] = useState(0);
  // Local invitation links of accounts still waiting to confirm, by user id.
  const [invites, setInvites] = useState<Map<string, string>>(() => new Map());
  const [history, setHistory] = useState<Audit[]>([]),
    [busy, setBusy] = useState(false),
    [revokeRow, setRevokeRow] = useState<Assignment | null>(null);
  const [removePerson, setRemovePerson] = useState<Person | null>(null);
  const [recipientId, setRecipientId] = useState("");
  const [grantFeedback, setGrantFeedback] = useState<{
    message: string;
    error: boolean;
  } | null>(null);
  function navigate(next: string) {
    setNotification(null);
    if (next !== "budgets") {
      const url = new URL(window.location.href);
      if (url.searchParams.has("expense")) {
        for (const key of ["budgetOrg", "budgetYear", "expense"])
          url.searchParams.delete(key);
        window.history.replaceState(window.history.state, "", url);
      }
    }
    setTab(next);
  }
  const registration = useRef<HTMLDialogElement>(null),
    revocation = useRef<HTMLDialogElement>(null);
  // The handover badge follows the account and refreshes when the user moves between tabs.
  const userId = user?.id;
  const hasWorkspace = Boolean(workspace);
  useEffect(() => {
    if (!userId || !hasWorkspace) return;
    let alive = true;
    api<{ count: number }>("/handovers/unread")
      .then((value) => alive && setHandoverUnread(value.count))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [userId, hasWorkspace, tab]);

  useEffect(() => {
    if (!workspace) return;
    if (
      scopeId &&
      !workspace.grant_options.some((o) => o.unit_id === scopeId)
    ) {
      setScopeId("");
      setRole("");
      setRecipientId("");
    } else if (
      role &&
      !workspace.grant_options.some(
        (o) => o.unit_id === scopeId && o.role === role,
      )
    ) {
      setRole("");
      setRecipientId("");
    }
  }, [workspace, scopeId, role]);
  useEffect(() => {
    if (!workspace || sandbox) return;
    let live = true;
    api<{ messages: { user_id: string; link: string }[] }>(
      "/invitations/outbox",
    )
      .then((data) => {
        if (live)
          setInvites(new Map(data.messages.map((m) => [m.user_id, m.link])));
      })
      .catch(() => {
        if (live) setInvites(new Map());
      });
    return () => {
      live = false;
    };
  }, [workspace, sandbox]);
  async function refresh() {
    setWorkspace(await api<Workspace>("/workspace"));
  }
  useEffect(() => {
    let alive = true;
    async function restoreSession() {
      try {
        const config = await api<{ mode: string; database?: string }>(
          "/health",
        );
        if (alive) {
          setSandbox(config.mode === "sandbox");
        }
        const value = await api<Person>("/me");
        const work =
          value.sandbox_role === "root" || value.sandbox_role === "pending"
            ? null
            : await api<Workspace>("/workspace");
        if (alive) {
          setUser(value);
          setWorkspace(work);
        }
      } catch {
        // An unauthenticated visitor starts at the login screen.
      } finally {
        if (alive) setLoading(false);
      }
    }
    void restoreSession();
    return () => {
      alive = false;
    };
  }, []);
  function path(id: string): string {
    const item = workspace?.units.find((u) => u.id === id);
    if (!item) return id;
    const label = item.active ? item.name : `${item.name} (삭제됨)`;
    return item.parent_id ? `${path(item.parent_id)} / ${label}` : label;
  }
  async function perform(
    action: () => Promise<unknown>,
    success: string | (() => string),
    feedback?: (message: string, error: boolean) => void,
  ) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      await refresh();
      const message = typeof success === "function" ? success() : success;
      if (feedback) feedback(message, false);
      else setNotice(message);
    } catch (e) {
      if (feedback) feedback((e as Error).message, true);
      else setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function login(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    setError("");
    setBusy(true);
    try {
      const value = await api<Person>("/auth/login", Object.fromEntries(data));
      const work =
        value.sandbox_role === "root" || value.sandbox_role === "pending"
          ? null
          : await api<Workspace>("/workspace");
      setUser(value);
      setWorkspace(work);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function logout() {
    try {
      await api("/auth/logout", {});
      setUser(null);
      setWorkspace(null);
      setHistory([]);
      setError("");
      setNotice("");
      navigate("overview");
      setSearch("");
      setShowAllPeople(false);
      setDirect(false);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  async function activity() {
    navigate("activity");
    setError("");
    try {
      setHistory(await api<Audit[]>("/audit"));
    } catch (e) {
      setHistory([]);
      setError((e as Error).message);
    }
  }
  async function grant(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    setGrantFeedback(null);
    const parent = workspace?.assignments.find(
      (a) => a.id === data.get("prerequisite_id"),
    );
    await perform(
      () =>
        api("/assignments", {
          user_id: data.get("user_id"),
          unit_id: data.get("unit_id"),
          role: data.get("role"),
          starts_at:
            role === "chair"
              ? parent?.starts_at
              : new Date(
                  `${data.get("starts_at")}T00:00:00+09:00`,
                ).toISOString(),
          ends_at:
            role === "chair"
              ? parent?.ends_at
              : inclusiveEndInstant(String(data.get("ends_at"))),
          prerequisite_id:
            role === "chair" ? data.get("prerequisite_id") : null,
          election_note: role === "chair" ? data.get("election_note") : "",
        }),
      "역할을 등록했습니다. 기간과 담당 범위를 확인해 주세요.",
      (message, error) => setGrantFeedback({ message, error }),
    );
  }
  async function register(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    const data = {
      ...Object.fromEntries(fields),
      unit_ids: fields.getAll("unit_ids"),
    };
    if (!data.unit_ids.length) {
      setError("소속을 한 개 이상 선택해 주세요.");
      return;
    }
    let restored = false;
    await perform(
      async () => {
        const result = await api<{ restored: boolean }>("/users", data);
        restored = result.restored;
        registration.current?.close();
        setSearch("");
        setShowAllPeople(true);
      },
      () =>
        restored
          ? "삭제했던 담당자 계정을 복구했습니다. 로컬 수신함에서 새 초대 인증을 완료해 주세요. 이전 역할은 복구되지 않습니다."
          : "가상 담당자를 등록했습니다. 로컬 수신함에서 초대 인증을 완료한 뒤 로그인할 수 있습니다.",
    );
  }
  async function revoke(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const reason = new FormData(e.currentTarget).get("reason");
    await perform(async () => {
      await api(`/assignments/${revokeRow?.id}/revoke`, { reason });
      revocation.current?.close();
      setRevokeRow(null);
    }, "역할을 회수했습니다. 연결된 의장 자격과 활동 이력을 함께 확인해 주세요.");
  }
  if (loading)
    return (
      <main className="loading">연이음의 업무 공간을 불러오고 있습니다…</main>
    );
  if (sandbox === null)
    return <main className="loading">서버에 연결할 수 없습니다.</main>;
  if (sandbox && (!user || !workspace))
    return (
      <SandboxAccess
        user={user}
        busy={busy}
        error={error}
        onLogin={login}
        onLogout={logout}
      />
    );
  if (!user || !workspace)
    return (
      <main className="login-page">
        <LoginBackdrop />
        <header className="login-top">
          <Brand />
          <span className="login-school">
            연암공과대학교<span aria-hidden="true">/</span>학생자치기구 통합
            운영
          </span>
          <span className="login-mode">로컬 시연</span>
        </header>
        <section className="login-card" aria-labelledby="login-title">
          <img
            className="login-mascot"
            src="/brand/cornbee.png"
            alt="연암공과대학교 마스코트 커너비"
            width="64"
            height="64"
          />
          <h2 id="login-title">연이음에 오신 것을 환영합니다</h2>
          <p className="login-lede">
            담당자는 바뀌어도, 우리의 기록은 이어지도록.
          </p>
          <form onSubmit={login}>
            <label>
              시연 계정
              {direct ? (
                <input
                  name="identifier"
                  required
                  autoComplete="username"
                  placeholder="등록한 가상 학번"
                />
              ) : (
                <select name="identifier" defaultValue="staff-demo">
                  <option value="staff-demo">
                    담당 선생님 · 최초 학회장 등록
                  </option>
                  <option value="student-chair">
                    의장 · 스마트소프트웨어학과 학회장 겸임
                  </option>
                  <option value="student-head">기계공학과 학회장</option>
                  <option value="student-vice">
                    스마트소프트웨어학과 부학회장
                  </option>
                  <option value="student-rep">
                    스마트소프트웨어학과 1학년 A반 대표
                  </option>
                  <option value="student-new">신규 담당자 · 역할 미부여</option>
                  <option value="student-other">총학생회 학생회장</option>
                </select>
              )}
            </label>
            <button
              className="text-button"
              type="button"
              onClick={() => setDirect(!direct)}
            >
              {direct ? "기본 시연 계정 선택" : "등록한 계정 직접 입력"}
            </button>
            <label>
              비밀번호
              <input
                name="password"
                type="password"
                autoComplete="current-password"
                required
                defaultValue="Yeonieum-demo-2026!"
              />
            </label>
            <button className="primary" disabled={busy}>
              {busy ? "로그인 중…" : "업무 공간으로 들어가기"}
            </button>
          </form>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <aside className="demo-note">
            가상 데이터만 쓰는 시연입니다. 실제 개인정보와 학교 자료는 입력하지
            마세요.
            <br />
            시연 비밀번호 <code>Yeonieum-demo-2026!</code>
          </aside>
        </section>
        <p className="login-foot">
          총학생회, 학과협의회, 신문방송국, 연합동아리, 모니터링단이 함께 씁니다
        </p>
      </main>
    );
  const own = workspace.assignments.filter(
    (a) => a.user_id === user.id && a.effective,
  );
  const normalizeSearch = (value: string) =>
    value.replace(/\s+/g, "").toLocaleLowerCase();
  const query = normalizeSearch(search);
  const leaderIds = new Set(workspace.contacts.map((p) => p.id));
  const people = workspace.users.filter(
    (p) =>
      !query ||
      [
        p.name,
        ...(p.unit_ids || []).map(path),
        ...workspace.assignments
          .filter((a) => a.user_id === p.id && !a.revoked_at)
          .map((a) => path(a.unit_id)),
      ].some((value) => normalizeSearch(value).includes(query)),
  );
  const visiblePeople =
    query || showAllPeople ? people : people.filter((p) => leaderIds.has(p.id));
  const hiddenPeopleCount = people.length - visiblePeople.length;
  // The teacher appoints each organization's representative (총학생회장, 국장, 연합동아리장 …)
  // and each department's 학회장; others see the roles they may grant. 의장 needs an election
  // record and is not offered here.
  const grantChoices = workspace.grant_options
    .filter((o) => {
      if (o.role === "chair") return false;
      if (!user.is_admin) return true;
      const target = workspace.units.find((u) => u.id === o.unit_id);
      return (
        (o.role === "head" && target?.kind === "organization") ||
        o.role === "department_head"
      );
    })
    .sort((left, right) =>
      path(left.unit_id).localeCompare(path(right.unit_id), "ko"),
    );
  const affiliation = (person: Person) =>
    (person.unit_ids || [])
      .map((id) => workspace.units.find((u) => u.id === id)?.org_id)
      .filter((id, index, all) => id && all.indexOf(id) === index)
      .map((id) => workspace.units.find((u) => u.id === id)?.name)
      .join(", ");
  const currentRoles = (personId: string) =>
    workspace.assignments.filter(
      (a) =>
        a.user_id === personId &&
        !a.revoked_at &&
        (a.effective ||
          new Date(a.starts_at) > new Date(workspace.server_time)),
    );
  // A class rep's label already names its grade and class; beside the path, keep the role only.
  const roleName = (roleKey: string, label: string) =>
    roleKey === "class_rep" ? label.split(" ").pop() || label : label;
  const canRevoke = (a: Assignment) =>
    !a.revoked_at &&
    a.user_id !== user.id &&
    Boolean(
      user.is_admin ||
      workspace.grant_options.some(
        (o) => o.unit_id === a.unit_id && o.role === a.role,
      ),
    );
  const registerUnits = workspace.units.filter((u) =>
    user.is_admin
      ? u.kind === "organization" && Boolean(u.active)
      : workspace.grant_options.some((o) => o.unit_id === u.id),
  );
  const nowYear = seoulYear(workspace.server_time);
  const canAudit = Boolean(
    user.is_admin || own.some((a) => ["head", "chair"].includes(a.role)),
  );
  return (
    <WorkspaceShell
      workspace={workspace}
      user={user}
      tab={tab}
      canAudit={canAudit}
      handoverUnread={handoverUnread}
      sectionNavigationRef={setSectionNavigation}
      onNavigate={navigate}
      onActivity={() => void activity()}
      onLogout={() => void logout()}
      onOpenNotification={(target) => {
        navigate(target.kind === "document" ? "documents" : "overview");
        setNotification(target);
      }}
    >
      <main className="content">
        {tab !== "documents" && tab !== "knowledge" && (
          <div className="page-heading">
            <div>
              <h1>
                {tab === "overview"
                  ? `${user.name}${user.name.endsWith("선생님") ? "" : "님"}, 환영합니다.`
                  : tab === "roles"
                    ? "조직과 담당자 관리"
                    : tab === "budgets"
                      ? "예산과 정산"
                      : tab === "handovers"
                        ? "인수인계"
                        : "업무의 흐름을 기록합니다"}
              </h1>
              <p className="muted">
                {tab === "overview"
                  ? "오늘의 일정을 확인하고, 단체 자료와 인수인계 기록을 찾아보세요."
                  : tab === "roles"
                    ? "직책과 담당 범위, 임기를 함께 확인하고 권한을 부여합니다."
                    : tab === "budgets"
                      ? "단체별 연간 예산과 실제 지출·검토·정산을 확인합니다."
                      : tab === "handovers"
                        ? "자료와 업무를 다음 담당자에게 전달하고 인수 확인을 남깁니다."
                        : "역할 변경의 주체와 시각을 확인하세요."}
              </p>
            </div>
            <div className="date-label">
              {date(workspace.server_time)}
              <small>현재 서버 시각 기준</small>
            </div>
          </div>
        )}
        {error && (
          <div role="alert" className="error banner">
            {error}
          </div>
        )}
        {notice && (
          <div role="status" className="success banner">
            {notice}
          </div>
        )}
        {tab === "documents" && (
          <DocumentLibrary
            time={workspace.server_time}
            isAdmin={Boolean(user.is_admin)}
            navigationTarget={sectionNavigation}
            notification={
              notification?.kind === "document" ? notification : null
            }
          />
        )}
        {tab === "budgets" && <BudgetWorkspace user={user} />}
        {tab === "knowledge" && (
          <KnowledgeWorkspace
            key={user.id}
            onOpenLibrary={() => navigate("documents")}
            onOpenDocument={(id) => {
              navigate("documents");
              setNotification({ kind: "document", id });
            }}
          />
        )}
        {tab === "handovers" && (
          <HandoverWorkspace
            user={user}
            onUnreadChange={setHandoverUnread}
            onOpenDocument={(id) => {
              navigate("documents");
              setNotification({ kind: "document", id });
            }}
          />
        )}
        {tab === "overview" && (
          <Dashboard
            workspace={workspace}
            userId={user.id}
            onNavigate={setTab}
            notification={
              notification?.kind === "calendar" ? notification : null
            }
          />
        )}
        {tab === "roles" && (
          <>
            {Boolean(user.is_admin) && (
              <OrganizationManagement
                units={workspace.units}
                onChanged={refresh}
              />
            )}
            {user.sandbox_role === "teacher" && (
              <SignupManagement units={workspace.units} onChanged={refresh} />
            )}
            <div className="roles-main">
              <div className="panel people-panel">
                <div className="section-heading">
                  <div>
                    <h2>
                      담당자 목록 <span className="count">{people.length}</span>
                    </h2>
                    <p className="muted">
                      자치단체장부터 표시합니다. 더보기로 나머지 담당자를
                      확인하세요. 연락처와 학번은 허용된 관리 범위에서만
                      표시됩니다.
                    </p>
                  </div>
                  {!sandbox && (
                    <button
                      className="primary"
                      disabled={!registerUnits.length}
                      onClick={() => registration.current?.showModal()}
                    >
                      ＋ 가상 담당자 등록
                    </button>
                  )}
                </div>
                <label className="search">
                  담당자 검색
                  <input
                    placeholder="이름 또는 단체명으로 검색"
                    value={search}
                    onChange={(e) => {
                      setSearch(e.target.value);
                      setShowAllPeople(false);
                    }}
                  />
                </label>
                <div className="table-scroll" id="people-list">
                  <table>
                    <thead>
                      <tr>
                        <th>담당자</th>
                        <th>소속</th>
                        <th>역할</th>
                        <th>담당 정보</th>
                        {Boolean(user.is_admin) && <th>관리</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {visiblePeople.map((p) => (
                        <tr key={p.id}>
                          <td>
                            <strong>{p.name}</strong>
                          </td>
                          <td>
                            {p.unit_ids?.length
                              ? p.unit_ids.map((id) => (
                                  <div key={id}>{path(id)}</div>
                                ))
                              : "학생성공센터"}
                          </td>
                          <td className="person-roles">
                            {currentRoles(p.id).length ? (
                              currentRoles(p.id).map((a) => {
                                const label = roleName(
                                  a.role,
                                  a.role_label || workspace.roles[a.role],
                                );
                                return (
                                  <div key={a.id}>
                                    <span>
                                      {path(a.unit_id)} · {label}
                                      {!a.effective && (
                                        <small> (시작 대기)</small>
                                      )}
                                    </span>
                                    {canRevoke(a) && (
                                      <button
                                        type="button"
                                        className="text-button"
                                        aria-label={`${p.name} ${label} 회수`}
                                        onClick={() => {
                                          setRevokeRow(a);
                                          revocation.current?.showModal();
                                        }}
                                      >
                                        회수
                                      </button>
                                    )}
                                  </div>
                                );
                              })
                            ) : (
                              <span className="muted">없음</span>
                            )}
                          </td>
                          <td>
                            {p.identifier ? (
                              <>
                                <div>{p.identifier}</div>
                                {p.email_verified === 0 && (
                                  <small>
                                    초대 인증 대기(로컬)
                                    {invites.get(p.id) && (
                                      <>
                                        {" · "}
                                        <a
                                          href={invites.get(p.id)}
                                          target="_blank"
                                          rel="noopener noreferrer"
                                          aria-label={`${p.name} 초대 확인 열기`}
                                        >
                                          초대 확인 열기
                                        </a>
                                      </>
                                    )}
                                  </small>
                                )}
                                <small>
                                  {p.email} · {p.phone}
                                </small>
                              </>
                            ) : (
                              <span className="muted">열람 범위 제한</span>
                            )}
                          </td>
                          {Boolean(user.is_admin) && (
                            <td>
                              {!p.is_admin && (
                                <button
                                  className="text-button"
                                  onClick={() => setRemovePerson(p)}
                                  aria-label={`${p.name} 제거`}
                                >
                                  제거
                                </button>
                              )}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {!visiblePeople.length && (
                    <p className="empty">
                      {query
                        ? "검색 결과가 없습니다."
                        : "표시할 자치단체장이 없습니다. 더보기로 나머지 담당자를 확인하세요."}
                    </p>
                  )}
                </div>
                {!query && (hiddenPeopleCount > 0 || showAllPeople) && (
                  <button
                    type="button"
                    className="people-more"
                    aria-expanded={showAllPeople}
                    aria-controls="people-list"
                    onClick={() => setShowAllPeople(!showAllPeople)}
                  >
                    {showAllPeople
                      ? "접기 · 자치단체장만 보기"
                      : `더보기 · 나머지 담당자 ${hiddenPeopleCount}명`}
                  </button>
                )}
              </div>
              <section className="panel grant-panel">
                <h2>역할 부여</h2>
                <p className="muted">
                  {user.is_admin
                    ? "등록된 학생 중에서 총학생회장·학회장·국장·연합동아리장 같은 단체 대표를 지정합니다."
                    : "내가 지정할 수 있는 역할을 고르고 담당자를 지정합니다."}{" "}
                  본인의 권한은 변경할 수 없습니다.
                </p>
                {grantChoices.length ? (
                  <form
                    onSubmit={grant}
                    onInvalid={() =>
                      setGrantFeedback({
                        message: "역할·대상 담당자·임기를 확인해 주세요.",
                        error: true,
                      })
                    }
                  >
                    <label>
                      역할
                      <select
                        aria-label="역할"
                        value={scopeId && role ? `${scopeId}|${role}` : ""}
                        required
                        onChange={(e) => {
                          const [unitId, roleKey] = e.target.value.split("|");
                          setScopeId(unitId);
                          setRole(roleKey);
                          setGrantFeedback(null);
                        }}
                      >
                        <option value="" disabled>
                          지정할 역할 선택
                        </option>
                        {grantChoices.map((o) => (
                          <option
                            key={`${o.unit_id}|${o.role}`}
                            value={`${o.unit_id}|${o.role}`}
                          >
                            {path(o.unit_id)} · {roleName(o.role, o.label)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <input type="hidden" name="unit_id" value={scopeId} />
                    <input type="hidden" name="role" value={role} />
                    <label>
                      대상 담당자
                      <select
                        name="user_id"
                        required
                        value={recipientId}
                        onChange={(e) => {
                          setRecipientId(e.target.value);
                          setGrantFeedback(null);
                        }}
                      >
                        <option value="" disabled>
                          학생 선택
                        </option>
                        {workspace.users
                          .filter((p) => p.id !== user.id && !p.is_admin)
                          .map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                              {affiliation(p) ? ` · ${affiliation(p)}` : ""}
                            </option>
                          ))}
                      </select>
                    </label>
                    <div className="date-inputs">
                      <label>
                        임기 시작
                        <input
                          name="starts_at"
                          type="date"
                          required
                          defaultValue={`${nowYear}-01-01`}
                        />
                      </label>
                      <label>
                        임기 종료 (당일 포함)
                        <input
                          name="ends_at"
                          type="date"
                          required
                          defaultValue={`${nowYear}-12-31`}
                        />
                      </label>
                    </div>
                    {grantFeedback && (
                      <p
                        role={grantFeedback.error ? "alert" : "status"}
                        className={grantFeedback.error ? "error" : "success"}
                      >
                        {grantFeedback.message}
                      </p>
                    )}
                    <button className="primary" disabled={busy}>
                      {busy ? "저장 중…" : "역할 부여하기"}
                    </button>
                  </form>
                ) : (
                  <div className="empty">
                    현재 역할에는 추가 역할 부여 권한이 없습니다.
                  </div>
                )}
              </section>
            </div>
          </>
        )}
        {tab === "activity" && (
          <section className="panel">
            <h2>최근 변경 이력</h2>
            <p className="muted">
              선생님은 전체, 최고 책임자는 자기 단체 이력을 조회합니다.
            </p>
            {history.map((item) => (
              <article className="audit-row" key={item.id}>
                <span className="timeline-dot"></span>
                <div>
                  <strong>{labels[item.action] || item.action}</strong>
                  <p>
                    {path(item.org_id)} · 처리자{" "}
                    {workspace.users.find((p) => p.id === item.actor_id)
                      ?.name || "이전 담당자"}
                  </p>
                  <small>
                    {new Date(item.at).toLocaleString("ko-KR")} · 대상{" "}
                    {item.target_id}
                  </small>
                </div>
              </article>
            ))}
            {!history.length && !error && (
              <p className="empty">아직 기록된 변경이 없습니다.</p>
            )}
          </section>
        )}
        <footer>
          연이음 · 기록을 잇고, 다음을 준비합니다.
          <span>조직 · 권한 · 자료실 · 예산 · 인수인계 로컬 프로토타입</span>
        </footer>
      </main>
      <RemovePersonDialog
        person={removePerson}
        onClose={() => setRemovePerson(null)}
        onChanged={refresh}
      />
      <dialog ref={registration}>
        <form onSubmit={register}>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <div className="section-heading">
            <h2>가상 담당자 등록</h2>
            <button
              type="button"
              className="text-button"
              onClick={() => registration.current?.close()}
            >
              닫기
            </button>
          </div>
          <p className="muted">
            실제 개인정보를 입력하지 마세요. 등록 후 역할을 별도로 부여합니다.
          </p>
          <label>
            이름
            <input name="name" required maxLength={60} />
          </label>
          <label>
            초대 대상 이메일
            <input name="email" type="email" required />
          </label>
          <label>
            가상 학번
            <input
              name="identifier"
              required
              minLength={8}
              maxLength={8}
              pattern="[0-9]{8}"
              inputMode="numeric"
              title="학번은 숫자 8자리로 입력해 주세요."
            />
            <small className="muted">
              숫자 8자리 · 실제 학적 여부는 학교 연동 전까지 확인하지 않습니다.
            </small>
          </label>
          <label>
            가상 전화번호
            <input
              name="phone"
              type="tel"
              inputMode="numeric"
              required
              placeholder="010-0000-0000"
              maxLength={13}
              onChange={(e) => {
                e.target.value = formatPhone(e.target.value);
              }}
            />
          </label>
          <fieldset className="membership-options">
            <legend>소속 (여러 개 선택 가능)</legend>
            {registerUnits.map((u) => (
              <label key={u.id}>
                <input type="checkbox" name="unit_ids" value={u.id} />
                {path(u.id)}
              </label>
            ))}
            <small className="muted">
              한 개 이상 선택해 주세요. 소속을 추가해도 업무 권한은 자동
              부여되지 않습니다.
            </small>
          </fieldset>
          {Boolean(user.is_admin) && (
            <p className="form-note">
              단체만 선택해 등록한 뒤, 역할 부여에서 필요한 학과·학년·반 범위를
              지정합니다.
            </p>
          )}
          <label>
            시연 비밀번호
            <input
              name="password"
              type="password"
              required
              minLength={8}
              maxLength={128}
              pattern={String.raw`(?=.*[0-9])(?=.*[\p{P}\p{S}]).{8,128}`}
              title="8자 이상이며 숫자와 특수문자를 포함해야 합니다."
              defaultValue="Yeonieum-demo-2026!"
            />
          </label>
          <p className="form-note">
            비밀번호는 8자 이상, 숫자·특수문자 포함입니다. 등록 시 로컬 초대
            링크를 만들며 외부 이메일은 발송하지 않습니다. 삭제한 학번과
            이메일이 모두 같으면 기존 계정을 복구합니다.
          </p>
          <button className="primary" disabled={busy}>
            담당자 등록
          </button>
        </form>
      </dialog>
      <dialog ref={revocation}>
        <form onSubmit={revoke}>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <h2>역할 회수</h2>
          <p>
            회수된 역할은 다음 요청부터 사용할 수 없습니다.
            <br />
            학회장 자격에 연결된 의장 역할도 함께 종료됩니다.
          </p>
          <label>
            회수 사유
            <textarea name="reason" minLength={2} maxLength={300} required />
          </label>
          <div className="dialog-actions">
            <button type="button" onClick={() => revocation.current?.close()}>
              취소
            </button>
            <button className="danger" disabled={busy}>
              역할 회수
            </button>
          </div>
        </form>
      </dialog>
    </WorkspaceShell>
  );
}
