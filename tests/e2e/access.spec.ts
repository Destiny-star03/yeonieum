import { test, expect, login } from "../../apps/web/tests/browser-fixtures";
import { mkdir } from "node:fs/promises";

test("의장 겸임 확인, 역할 하나 골라 부여, 새로고침 후 담당자 목록에 유지", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await login(page, "student-chair");
  await expect(page.locator(".workspace-account")).toHaveAttribute(
    "title",
    /의장.*학회장|학회장.*의장/,
  );
  await mkdir("../../local-data/preview", { recursive: true });
  await page.screenshot({
    path: "../../local-data/preview/desktop.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  const form = page
    .locator("form")
    .filter({ has: page.getByRole("button", { name: "역할 부여하기" }) });
  // One choice names both the place and the role; the old 단체·담당 범위 selects are gone.
  await expect(form.getByLabel("담당 범위")).toHaveCount(0);
  await form
    .getByLabel("역할", { exact: true })
    .selectOption("software-2-A|class_rep");
  await form.getByLabel("대상 담당자").selectOption("member");
  const year = new Intl.DateTimeFormat("en", {
    timeZone: "Asia/Seoul",
    year: "numeric",
  }).format(
    new Date(
      (await (await page.request.get("/api/workspace")).json()).server_time,
    ),
  );
  await expect(form.getByLabel("임기 시작")).toHaveValue(`${year}-01-01`);
  await expect(form.getByLabel("임기 종료 (당일 포함)")).toHaveValue(
    `${year}-12-31`,
  );
  await form.getByRole("button", { name: "역할 부여하기" }).click();
  await expect(page.getByRole("status")).toContainText("역할을 등록했습니다");
  const work = await (await page.request.get("/api/workspace")).json();
  const saved = work.assignments.find(
    (a: { user_id: string; role: string; revoked_at: string | null }) =>
      a.user_id === "member" && a.role === "class_rep" && !a.revoked_at,
  );
  expect(new Date(saved.ends_at).toISOString()).toBe(
    new Date(`${Number(year) + 1}-01-01T00:00:00+09:00`).toISOString(),
  );
  await page.reload();
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  // The 역할과 임기 cards are gone; each person's roles sit in the people list.
  await expect(page.locator(".assignments-panel")).toHaveCount(0);
  await page.getByLabel("담당자 검색").fill("가상 신규 담당자");
  const row = page.getByRole("row").filter({ hasText: "가상 신규 담당자" });
  await expect(row).toContainText("2학년 / A반 · 반대표");
  await expect(
    row.getByRole("button", { name: "가상 신규 담당자 반대표 회수" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("모바일 반대표의 재위임과 연락처 제한, 로그아웃", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, "student-rep");
  await page.screenshot({
    path: "../../local-data/preview/mobile.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  await expect(
    page.getByText("현재 역할에는 추가 역할 부여 권한이 없습니다."),
  ).toBeVisible();
  await page
    .locator(".people-panel")
    .getByRole("button", { name: /더보기 · 나머지 담당자/ })
    .click();
  await expect(
    page.getByRole("cell", { name: "가상 반대표", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("cell", { name: "가상 의장", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "활동 이력", exact: true }),
  ).toBeDisabled();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "로그아웃", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "연이음에 오신 것을 환영합니다" }),
  ).toBeVisible();
});

test("선생님의 신규 담당자 등록과 직접 계정 로그인", async ({ page }) => {
  await login(page, "staff-demo");
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  await page.getByRole("button", { name: "＋ 가상 담당자 등록" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("이름", { exact: true }).fill("가상 첫 학회장 후보");
  await dialog.getByLabel("초대 대상 이메일").fill("browser-new@demo.invalid");
  await dialog.getByLabel("가상 학번").fill("20260010");
  await expect(dialog.getByRole("checkbox")).toHaveCount(5);
  await dialog
    .getByRole("checkbox", { name: "학과협의회", exact: true })
    .check();
  await dialog.getByRole("checkbox", { name: "총학생회", exact: true }).check();
  const password = dialog.getByLabel("시연 비밀번호");
  for (const value of ["abc123!", "abcdefgh!", "abcd1234"]) {
    await password.fill(value);
    expect(
      await password.evaluate((e: HTMLInputElement) => e.checkValidity()),
    ).toBe(false);
  }
  await password.fill("abcd123!");
  expect(
    await password.evaluate((e: HTMLInputElement) => e.checkValidity()),
  ).toBe(true);
  await dialog.getByLabel("가상 전화번호").fill("01012345678");
  await expect(dialog.getByLabel("가상 전화번호")).toHaveValue("010-1234-5678");
  await dialog
    .getByRole("button", { name: "담당자 등록", exact: true })
    .click();
  await expect(page.getByRole("status")).toContainText(
    "가상 담당자를 등록했습니다",
  );
  const registeredRow = page
    .getByRole("row")
    .filter({ hasText: "가상 첫 학회장 후보" });
  await expect(registeredRow).toContainText("학과협의회");
  await expect(registeredRow).toContainText("총학생회");
  await acceptInvite(page, "가상 첫 학회장 후보");
  await page.getByRole("button", { name: "로그아웃", exact: true }).click();
  await page.getByRole("button", { name: "등록한 계정 직접 입력" }).click();
  await page.getByLabel("시연 계정").fill("20260010");
  await page.getByLabel("비밀번호", { exact: true }).fill("abcd123!");
  await page.getByRole("button", { name: "업무 공간으로 들어가기" }).click();
  await expect(
    page.getByRole("heading", {
      name: "가상 첫 학회장 후보님, 환영합니다.",
      level: 1,
    }),
  ).toBeVisible();
  await expect(
    page.getByText("현재 유효한 업무 역할이 없습니다."),
  ).toContainText("현재 유효한 업무 역할이 없습니다.");
});

test("관리자 단체 추가, 기존 계정 역할 피드백, 확인 문구로 담당자 제거와 단체 삭제", async ({
  page,
}) => {
  await login(page, "staff-demo");
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  await page.getByLabel("새 단체명").fill("가상 신설단체");
  await page.getByRole("button", { name: "단체 추가", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("단체를 추가했습니다");
  await page.getByRole("button", { name: "＋ 가상 담당자 등록" }).click();
  const registration = page.getByRole("dialog");
  await registration
    .getByLabel("이름", { exact: true })
    .fill("가상 신설 책임자");
  await registration
    .getByLabel("초대 대상 이메일")
    .fill("new-org@demo.invalid");
  await registration.getByLabel("가상 학번").fill("20260011");
  await registration.getByLabel("가상 전화번호").fill("01098765432");
  const orgCheckbox = registration.getByRole("checkbox", {
    name: "가상 신설단체",
    exact: true,
  });
  const orgId = await orgCheckbox.getAttribute("value");
  await orgCheckbox.check();
  await registration
    .getByRole("button", { name: "담당자 등록", exact: true })
    .click();
  const grant = page
    .locator("form")
    .filter({ has: page.getByRole("button", { name: "역할 부여하기" }) });
  await grant.getByRole("button", { name: "역할 부여하기" }).click();
  await expect(grant.getByRole("alert")).toContainText("확인해 주세요");
  // A new organization's representative is offered at once.
  await grant.getByLabel("역할", { exact: true }).selectOption(`${orgId}|head`);
  await grant
    .getByLabel("대상 담당자")
    .selectOption({ label: "가상 신설 책임자 · 가상 신설단체" });
  await grant.getByRole("button", { name: "역할 부여하기" }).click();
  await expect(grant.getByRole("status")).toContainText("역할을 등록했습니다");
  await grant.getByRole("button", { name: "역할 부여하기" }).click();
  await expect(grant.getByRole("alert")).toContainText("중복된 역할");
  await page
    .getByRole("button", { name: "가상 신설 책임자 제거", exact: true })
    .click();
  const removal = page.getByRole("dialog");
  await expect(removal.getByRole("heading")).toHaveText(
    "담당자를 제거하시겠습니까?",
  );
  await removal.getByLabel("확인 문구").fill("제거");
  await expect(
    removal.getByRole("button", { name: "담당자 제거", exact: true }),
  ).toBeDisabled();
  await removal.getByLabel("확인 문구").fill("제거하겠습니다");
  await removal
    .getByRole("button", { name: "담당자 제거", exact: true })
    .click();
  await expect(removal).not.toBeVisible();
  await expect(
    page.getByRole("cell", { name: "가상 신설 책임자", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "가상 신설단체 삭제", exact: true })
    .click();
  const deletion = page.getByRole("dialog");
  await expect(deletion.getByRole("heading")).toHaveText(
    "단체를 삭제하시겠습니까?",
  );
  await deletion.getByLabel("확인 문구").fill("삭제");
  await expect(
    deletion.getByRole("button", { name: "단체 삭제", exact: true }),
  ).toBeDisabled();
  await deletion.getByLabel("확인 문구").fill("삭제하겠습니다");
  await deletion
    .getByRole("button", { name: "단체 삭제", exact: true })
    .click();
  await expect(deletion).not.toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "가상 신설단체 삭제", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("cell", { name: "가상 신설 책임자", exact: true }),
  ).toHaveCount(0);
  await page.getByLabel("새 단체명").fill("가상 신설단체");
  await page.getByRole("button", { name: "단체 추가", exact: true }).click();
  await expect(page.getByRole("status")).toContainText(
    "삭제했던 단체를 복원했습니다",
  );
  await expect(
    page.getByRole("button", { name: "가상 신설단체 삭제", exact: true }),
  ).toHaveCount(1);
  await expect(
    page.getByRole("cell", { name: "가상 신설 책임자", exact: true }),
  ).toHaveCount(0);
});

async function acceptInvite(page: Parameters<typeof login>[0], name: string) {
  const link = await page
    .getByRole("link", { name: `${name} 초대 확인 열기` })
    .getAttribute("href");
  const recipient = await page.context().newPage();
  try {
    await recipient.goto(link!);
    await recipient.getByRole("button", { name: "초대 인증 완료하기" }).click();
    await expect(
      recipient.getByRole("heading", { name: "초대 인증을 완료했습니다" }),
    ).toBeVisible();
  } finally {
    await recipient.close();
  }
}

test("삭제 계정 재등록은 같은 계정으로 복구하고 새 초대만 허용", async ({
  page,
}) => {
  await login(page, "staff-demo");
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  async function register() {
    await page.getByRole("button", { name: "＋ 가상 담당자 등록" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("이름", { exact: true }).fill("가상 복구 후보");
    await dialog
      .getByLabel("초대 대상 이메일")
      .fill("restore-browser@demo.invalid");
    await dialog.getByLabel("가상 학번").fill("20260012");
    await dialog.getByLabel("가상 전화번호").fill("01012345678");
    await dialog
      .getByRole("checkbox", { name: "신문방송국", exact: true })
      .check();
    await dialog
      .getByRole("checkbox", { name: "연합동아리", exact: true })
      .check();
    await dialog
      .getByRole("button", { name: "담당자 등록", exact: true })
      .click();
    await expect(dialog).not.toBeVisible();
  }
  await register();
  const oldLink = await page
    .getByRole("link", { name: "가상 복구 후보 초대 확인 열기" })
    .getAttribute("href");
  await page
    .getByRole("button", { name: "가상 복구 후보 제거", exact: true })
    .click();
  await page.getByRole("dialog").getByLabel("확인 문구").fill("제거하겠습니다");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "담당자 제거", exact: true })
    .click();
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await register();
  await expect(page.getByRole("status")).toContainText(
    "삭제했던 담당자 계정을 복구했습니다",
  );
  const row = page.getByRole("row").filter({ hasText: "가상 복구 후보" });
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("신문방송국");
  await expect(row).toContainText("연합동아리");
  const old = await page.context().newPage();
  try {
    await old.goto(oldLink!);
    await old.getByRole("button", { name: "초대 인증 완료하기" }).click();
    await expect(old.getByRole("alert")).toContainText(
      "유효하지 않거나 만료된",
    );
  } finally {
    await old.close();
  }
  await acceptInvite(page, "가상 복구 후보");
});

test("담당자 더보기·이름/단체명 검색과 사람별 역할 표시", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, "staff-demo");
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  const people = page.locator(".people-panel");
  const search = people.getByLabel("담당자 검색");
  await expect(
    people.getByRole("cell", { name: "가상 학생회장", exact: true }),
  ).toBeVisible();
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toHaveCount(0);
  await people.getByRole("button", { name: /더보기 · 나머지 담당자/ }).click();
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toBeVisible();
  await people
    .getByRole("button", { name: "접기 · 자치단체장만 보기" })
    .click();
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toHaveCount(0);
  await search.fill("가상 부학회장");
  await expect(people.locator("tbody tr")).toHaveCount(1);
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toBeVisible();
  await search.fill(" 학과 협의회 ");
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toBeVisible();
  await expect(
    people.getByRole("cell", { name: "가상 첫 학회장 후보", exact: true }),
  ).toBeVisible();
  await expect(
    people.getByRole("cell", { name: "가상 학생회장", exact: true }),
  ).toHaveCount(0);
  await search.fill("총학생회");
  await expect(
    people.getByRole("cell", { name: "가상 첫 학회장 후보", exact: true }),
  ).toBeVisible();
  await expect(
    people.getByRole("cell", { name: "가상 학생회장", exact: true }),
  ).toBeVisible();
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toHaveCount(0);
  await search.fill("없는단체검색");
  await expect(people.getByText("검색 결과가 없습니다.")).toBeVisible();
  await search.fill("");
  await expect(
    people.getByRole("cell", { name: "가상 부학회장", exact: true }),
  ).toHaveCount(0);
  // Roles show per person in the list, with 회수 where allowed.
  await search.fill("가상 학생회장");
  const president = people
    .getByRole("row")
    .filter({ hasText: "가상 학생회장" });
  await expect(president).toContainText("총학생회 · 학생회장");
  await expect(
    president.getByRole("button", { name: /가상 학생회장 .* 회수/ }),
  ).toBeVisible();
  await search.fill("");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "로그아웃", exact: true }).click();
  await login(page, "student-rep");
  await page.getByRole("button", { name: "조직 · 권한", exact: true }).click();
  await search.fill("가상 학회장");
  await expect(people.locator("tbody tr")).toHaveCount(0);
  await expect(people.getByText("검색 결과가 없습니다.")).toBeVisible();
});
