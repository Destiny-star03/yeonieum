import { useEffect, useState, type FormEvent } from "react";
import { api, type Person, type Unit } from "../../shared/api";
import Brand from "../../shared/Brand";
import LoginBackdrop from "./LoginBackdrop";

type SignupQueue = {
  purpose: "teacher" | "member";
  accounts: {
    id: string;
    name: string;
    identifier: string;
    approved: number;
  }[];
};

export function SignupManagement({
  units = [],
  onChanged,
}: {
  units?: Unit[];
  onChanged?: () => Promise<void>;
}) {
  const [queue, setQueue] = useState<SignupQueue | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [selection, setSelection] = useState<Record<string, string>>({});

  useEffect(() => {
    let active = true;
    api<SignupQueue>("/auth/signup/manage")
      .then((value) => active && setQueue(value))
      .catch((e: Error) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, []);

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

  async function issueCode() {
    setCode("");
    const result = await api<{ code: string }>("/auth/signup/codes", {});
    setCode(result.code);
  }

  async function approve(id: string, enabled = true) {
    const target = `/auth/signup/${id}`;
    if (queue?.purpose === "teacher") {
      await api(`${target}/teacher`, { enabled });
    } else {
      await api(`${target}/memberships`, { unit_ids: [selection[id]] });
    }
    setQueue(await api<SignupQueue>("/auth/signup/manage"));
    await onChanged?.();
    setNotice(enabled ? "승인했습니다." : "선생님 권한을 회수했습니다.");
  }

  const teacherAccounts = queue?.purpose === "teacher";
  return (
    <section className="panel people-panel">
      <h2>{teacherAccounts ? "담당 선생님 권한 관리" : "회원가입 관리"}</h2>
      {queue && (
        <>
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => void run(issueCode)}
          >
            {teacherAccounts ? "선생님 초대 코드 발급" : "회원 초대 코드 발급"}
          </button>
          {code && (
            <label>
              초대 코드 · 24시간 이내 한 번 사용
              <input value={code} readOnly onFocus={(e) => e.target.select()} />
            </label>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void run(async () =>
                setQueue(await api<SignupQueue>("/auth/signup/manage")),
              )
            }
          >
            가입 목록 새로고침
          </button>
          {queue.accounts.map((account) => (
            <div key={account.id} className="assignment">
              <strong>
                {account.name} · {account.identifier}
              </strong>
              {teacherAccounts ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void run(() => approve(account.id, !account.approved))
                  }
                >
                  {account.approved
                    ? "운영 권한 회수"
                    : "선생님 운영 권한 부여"}
                </button>
              ) : account.approved ? (
                <span>소속 승인 완료</span>
              ) : (
                <>
                  <label>
                    소속 선택
                    <select
                      value={selection[account.id] ?? ""}
                      onChange={(e) =>
                        setSelection({
                          ...selection,
                          [account.id]: e.target.value,
                        })
                      }
                    >
                      <option value="">소속을 고르세요</option>
                      {units
                        .filter(
                          (unit) =>
                            unit.active &&
                            units.some(
                              (org) => org.id === unit.org_id && org.active,
                            ),
                        )
                        .map((unit) => (
                          <option key={unit.id} value={unit.id}>
                            {unit.id === unit.org_id
                              ? unit.name
                              : `${units.find((org) => org.id === unit.org_id)?.name} / ${unit.name}`}
                          </option>
                        ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    disabled={busy || !selection[account.id]}
                    onClick={() => void run(() => approve(account.id))}
                  >
                    소속 승인
                  </button>
                </>
              )}
            </div>
          ))}
        </>
      )}
      {notice && <p role="status">{notice}</p>}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </section>
  );
}

export function SandboxAccess({
  user,
  busy,
  error,
  onLogin,
  onLogout,
}: {
  user: Person | null;
  busy: boolean;
  error: string;
  onLogin: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  onLogout: () => Promise<void>;
}) {
  const [registering, setRegistering] = useState(false);
  const [sending, setSending] = useState(false);
  const [signupError, setSignupError] = useState("");
  const [notice, setNotice] = useState("");

  async function signup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    setSignupError("");
    setSending(true);
    try {
      await api("/auth/signup", { ...data, code: String(data.code).trim() });
      setRegistering(false);
      setNotice("가입했습니다. 로그인 후 승인 상태를 확인할 수 있습니다.");
    } catch (e) {
      setSignupError((e as Error).message);
    } finally {
      setSending(false);
    }
  }

  if (user)
    return (
      <main className="content">
        <Brand />
        <div className="page-heading">
          <h1>
            {user.sandbox_role === "root" ? "연이음 관리자" : "가입 승인 대기"}
          </h1>
          <button onClick={() => void onLogout()}>로그아웃</button>
        </div>
        {user.sandbox_role === "root" ? (
          <SignupManagement />
        ) : (
          <section className="panel">
            <p>
              가입한 계정의 권한을 확인하고 있습니다. 승인받으면 업무 공간을
              이용할 수 있습니다.
            </p>
            <button onClick={() => window.location.reload()}>
              승인 상태 다시 확인
            </button>
          </section>
        )}
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
      </main>
    );

  return (
    <main className="login-page">
      <LoginBackdrop />
      <header className="login-top">
        <Brand />
        <span className="login-school">
          연암공과대학교<span aria-hidden="true">/</span>학생자치기구 통합 운영
        </span>
      </header>
      <section className="login-card" aria-labelledby="login-title">
        <img
          className="login-mascot"
          src="/brand/cornbee.png"
          alt="연암공과대학교 마스코트 커너비"
          width="64"
          height="64"
        />
        <h2 id="login-title">
          {registering ? "초대 코드로 회원가입" : "연이음 로그인"}
        </h2>
        <p className="login-lede">학생자치기구의 기록과 업무를 잇는 공간</p>
        <form
          key={String(registering)}
          onSubmit={registering ? signup : onLogin}
        >
          {registering && (
            <label>
              초대 코드
              <input name="code" autoComplete="off" required />
            </label>
          )}
          {registering && (
            <label>
              표시 이름
              <input name="name" maxLength={60} required />
            </label>
          )}
          <label>
            아이디
            <input name="identifier" autoComplete="username" required />
          </label>
          <label>
            비밀번호
            <input
              name="password"
              type="password"
              autoComplete={registering ? "new-password" : "current-password"}
              minLength={registering ? 12 : 1}
              maxLength={128}
              required
            />
          </label>
          {registering && (
            <small>
              비밀번호는 숫자와 특수문자를 포함해 12자 이상으로 정해 주세요.
            </small>
          )}
          <button className="primary" disabled={busy || sending}>
            {registering ? "회원가입" : "로그인"}
          </button>
        </form>
        <button
          type="button"
          className="text-button"
          disabled={sending || busy}
          onClick={() => {
            setRegistering(!registering);
            setNotice("");
            setSignupError("");
          }}
        >
          {registering ? "로그인으로 돌아가기" : "초대 코드로 가입하기"}
        </button>
        {notice && <p role="status">{notice}</p>}
        {(registering ? signupError : error) && (
          <p role="alert" className="error">
            {registering ? signupError : error}
          </p>
        )}
      </section>
    </main>
  );
}
