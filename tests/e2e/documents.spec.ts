import {
  test,
  expect,
  login,
  openLibraryYearPicker,
} from "../../apps/web/tests/browser-fixtures";
import { mkdir, readFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import type { Locator, Page } from "@playwright/test";

async function dropFiles(
  page: Page,
  zone: Locator,
  files: { name: string; text: string; size?: number }[],
) {
  const transfer = await page.evaluateHandle((items) => {
    const data = new DataTransfer();
    const files = items.map((item) => {
      const file = new File([item.text], item.name, { type: "text/plain" });
      if (item.size) Object.defineProperty(file, "size", { value: item.size });
      data.items.add(file);
      return file;
    });
    Object.defineProperty(data, "files", { value: files });
    return data;
  }, files);
  await zone.dispatchEvent("dragenter", { dataTransfer: transfer });
  await zone.dispatchEvent("dragover", { dataTransfer: transfer });
  await zone.dispatchEvent("drop", { dataTransfer: transfer });
  await transfer.dispose();
}

test("간결한 등록창에서 드래그로 제목을 채우고 선택 정보 없이 개인 자료를 저장한다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1500, height: 1000 });
  const org = await setupLibrary(page);
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("보관할 담당 범위")).toHaveCount(0);
  await expect(dialog.getByLabel("설명", { exact: true })).not.toBeVisible();
  await expect(dialog.getByLabel("열람 대상")).toHaveValue("private");
  await expect(
    dialog.getByRole("button", { name: "파일 등록", exact: true }),
  ).toBeDisabled();
  await dialog.getByRole("button", { name: "파일 선택", exact: true }).focus();
  const chooser = page.waitForEvent("filechooser");
  await page.keyboard.press("Enter");
  await (
    await chooser
  ).setFiles({
    name: "처음 선택.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("synthetic first"),
  });
  await expect(dialog.getByLabel("자료 제목")).toHaveValue("처음 선택");
  await dialog.getByRole("button", { name: "선택한 파일 제거" }).click();
  await expect(
    dialog.getByRole("button", { name: "파일 선택", exact: true }),
  ).toBeFocused();
  await expect(
    dialog.getByRole("button", { name: "파일 등록", exact: true }),
  ).toBeDisabled();
  await dialog.getByRole("button", { name: "위치 변경", exact: true }).click();
  await dialog.getByLabel("보관할 담당 범위").selectOption(org.id);
  await dialog.getByLabel("학년도", { exact: true }).fill("2025");
  await dialog.getByRole("button", { name: "위치 변경", exact: true }).click();
  const zone = dialog.getByRole("group", { name: "파일 업로드 영역" });
  await dropFiles(page, zone, [
    { name: "가상 운영 안내.txt", text: "synthetic dragged file" },
  ]);
  await expect(dialog.getByLabel("자료 제목")).toHaveValue("가상 운영 안내");
  await expect(dialog.locator(".library-selected-file")).toContainText(
    "선택됨",
  );
  await expect(
    dialog.getByRole("button", { name: "파일 등록", exact: true }),
  ).toBeEnabled();
  await dialog.screenshot({
    path: "../../local-data/preview/library-upload-simple.png",
  });
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    const box = await dialog.boundingBox();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(width);
    await dialog.screenshot({
      path: `../../local-data/preview/library-upload-${width}.png`,
    });
  }
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const row = (
    await (await page.request.get("/api/documents?q=가상 운영 안내")).json()
  ).items[0];
  expect(row).toMatchObject({
    org_id: org.id,
    academic_year: 2025,
    category: "일반 자료",
    title: "가상 운영 안내",
    audience: "private",
  });
});

test("드래그 입력의 형식·용량 오류와 직접 작성한 제목을 보존한다", async ({
  page,
}) => {
  await setupLibrary(page);
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  const dialog = page.getByRole("dialog"),
    zone = dialog.getByRole("group", { name: "파일 업로드 영역" });
  let preparations = 0;
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/api/documents/uploads"))
      preparations++;
  });
  await dropFiles(page, zone, [{ name: "unsafe.exe", text: "synthetic" }]);
  await expect(dialog.getByRole("alert")).toContainText("지원하지 않는");
  await dropFiles(page, zone, [{ name: "empty.txt", text: "" }]);
  await expect(dialog.getByRole("alert")).toContainText("빈 파일");
  await dropFiles(page, zone, [
    { name: "large.txt", text: "", size: 200 * 1024 * 1024 + 1 },
  ]);
  await expect(dialog.getByRole("alert")).toContainText("200 MiB");
  await expect(
    dialog.getByRole("button", { name: "파일 등록", exact: true }),
  ).toBeDisabled();
  await dialog.getByLabel("자료 제목").fill("직접 정한 제목");
  await dropFiles(page, zone, [{ name: "changed.txt", text: "replacement" }]);
  await expect(dialog.getByLabel("자료 제목")).toHaveValue("직접 정한 제목");
  await expect(dialog.getByRole("alert")).toHaveCount(0);
  expect(preparations).toBe(0);
  await dialog.locator("summary").filter({ hasText: "추가 정보" }).click();
  await dialog.getByLabel("자료 종류", { exact: true }).fill("");
  await dialog.locator("summary").filter({ hasText: "추가 정보" }).click();
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  expect(preparations).toBe(1);
});

test("여러 파일을 등록하고 전송이 끊긴 항목만 중복 없이 다시 확인한다", async ({
  page,
}) => {
  await setupLibrary(page);
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const picker = dialog.getByLabel("업로드 파일");
  await expect(picker).toHaveAttribute("multiple", "");
  let preparations = 0;
  let attempts = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      request.url().endsWith("/api/documents/uploads")
    )
      preparations++;
  });
  await page.route("**/api/documents/uploads/*/content", async (route) => {
    attempts++;
    if (attempts === 2) {
      const committed = await route.fetch();
      expect(committed.ok()).toBeTruthy();
      await route.abort();
    } else if (attempts === 3) {
      await route.abort();
    } else {
      await route.continue();
    }
  });
  await dropFiles(
    page,
    dialog.getByRole("group", { name: "파일 업로드 영역" }),
    [
      { name: "가상 묶음-1.txt", text: "first" },
      { name: "가상 묶음-2.txt", text: "second" },
      { name: "가상 묶음-3.txt", text: "third" },
      { name: "invalid.exe", text: "invalid file" },
    ],
  );
  await expect(dialog.getByRole("alert")).toContainText("invalid.exe");
  await expect(
    dialog.getByRole("list", { name: "등록할 파일" }).getByRole("listitem"),
  ).toHaveCount(3);
  await dialog.getByLabel("가상 묶음-2.txt 제목").fill("가상 묶음-수정 제목");
  await dialog.getByRole("button", { name: "파일 3개 등록" }).click();
  await expect(
    dialog.getByText("1개 등록 · 2개 실패", { exact: false }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "실패한 파일 다시 시도" }).click();
  await expect(dialog).not.toBeVisible();
  expect(preparations).toBe(3);
  expect(attempts).toBe(4);
  const { items } = await (
    await page.request.get("/api/documents?q=가상%20묶음")
  ).json();
  expect(items.map((entry: { title: string }) => entry.title).sort()).toEqual([
    "가상 묶음-1",
    "가상 묶음-3",
    "가상 묶음-수정 제목",
  ]);
});

async function setupLibrary(page: import("@playwright/test").Page) {
  await login(page, "staff-demo");
  const name = `가상 자료실 ${Date.now()}`;
  const response = await page.request.post("/api/organizations", {
    headers: { origin: new URL(page.url()).origin },
    data: { name },
  });
  expect(response.ok()).toBeTruthy();
  const org = await response.json();
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "＋ 자료 등록" }),
  ).toBeEnabled();
  return org;
}

test("왼쪽에서 연도를 고르고 본문에서 단체를 골라 폴더와 파일을 관리한다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1800, height: 1100 });
  const org = await setupLibrary(page);
  const navigation = page.getByRole("navigation", { name: "주 메뉴" });
  const libraryNavigation = navigation.getByRole("group", {
    name: "자료 보관함",
  });
  const home = libraryNavigation.getByRole("region", { name: "연도별 자료실" });
  await expect(home).toBeVisible();
  await expect(
    page.getByRole("main").getByRole("group", { name: "자료 보관함" }),
  ).toHaveCount(0);
  await expect(
    page
      .getByRole("main")
      .getByRole("heading", { name: "자료실", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "메뉴 접기", exact: true }).click();
  await expect(libraryNavigation).toBeHidden();
  await page.getByRole("button", { name: "메뉴 펼치기", exact: true }).click();
  await expect(home).toBeVisible();
  await expect(
    libraryNavigation.getByRole("button", { name: "최근 자료", exact: true }),
  ).toHaveCount(0);
  const yearsToggle = home.getByRole("button", { name: "연도별 자료" });
  await expect(yearsToggle).toHaveAttribute("aria-expanded", "false");
  await expect(home.getByLabel("열어볼 연도")).toBeHidden();
  await openLibraryYearPicker(page);
  await expect(yearsToggle).toHaveAttribute("aria-expanded", "true");
  await home.getByLabel("열어볼 연도").fill("2025");
  await home.getByRole("button", { name: "열기", exact: true }).click();
  const organizationPicker = page
    .getByRole("main")
    .getByRole("region", { name: "단체별 자료실" });
  const organization = organizationPicker.getByRole("button", {
    name: org.name,
    exact: true,
  });
  await expect(
    libraryNavigation.getByRole("button", { name: org.name }),
  ).toHaveCount(0);
  await expect(organization).toBeVisible();
  await organization.click();
  await expect(organizationPicker).toHaveCount(0);
  await expect(
    libraryNavigation.getByRole("region", { name: "현재 단체" }),
  ).toContainText(org.name);
  const breadcrumbs = page.getByRole("navigation", { name: "자료실 경로" });
  await expect(breadcrumbs).toContainText("2025년");
  await breadcrumbs
    .getByRole("button", { name: "2025년", exact: true })
    .click();
  await expect(organization).toBeVisible();
  await organization.click();
  await page.getByRole("button", { name: "＋ 새 폴더", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("폴더 이름").fill("행사 기록");
  // Made where you are: no year, organization or sharing to pick.
  await expect(dialog.getByLabel("보관 연도")).toHaveCount(0);
  await expect(dialog.locator(".form-note")).toContainText(
    `2025년 ${org.name} · 단체 공유`,
  );
  await dialog
    .getByRole("button", { name: "폴더 만들기", exact: true })
    .click();
  await expect(dialog).not.toBeVisible();
  await expect(
    page.getByRole("navigation", { name: "자료실 경로" }),
  ).toContainText("행사 기록");
  await page.getByRole("button", { name: "＋ 새 폴더", exact: true }).click();
  await dialog.getByLabel("폴더 이름").fill("준비 자료");
  await expect(dialog.locator(".form-note")).toContainText("‘행사 기록’ 안에");
  await dialog
    .getByRole("button", { name: "폴더 만들기", exact: true })
    .click();
  await expect(dialog).not.toBeVisible();
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  await dialog.getByRole("button", { name: "위치 변경", exact: true }).click();
  await expect(dialog.getByLabel("학년도", { exact: true })).toHaveValue(
    "2025",
  );
  await expect(dialog.getByLabel("열람 대상")).toHaveValue("organization");
  await expect(dialog.getByLabel("열람 대상")).toBeDisabled();
  await dialog.getByLabel("자료 제목").fill("행사 안내문");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "안내문.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("가상 행사 안내"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await expect(
    page.locator(".library-document").filter({ hasText: "행사 안내문" }),
  ).toBeVisible();
  // Every place in the library opens in the same card view; the list view is one click away.
  await expect(
    page.locator(".library-card-grid .library-document"),
  ).toHaveCount(1);
  await page.getByRole("button", { name: "목록 보기", exact: true }).click();
  await expect(
    page.locator(".library-file-rows .library-document"),
  ).toHaveCount(1);
  await page
    .getByLabel("파일 형식 필터")
    .getByRole("button", { name: "PDF", exact: true })
    .click();
  await expect(page.locator(".library-document")).toHaveCount(0);
  await page
    .getByLabel("파일 형식 필터")
    .getByRole("button", { name: "TXT·CSV", exact: true })
    .click();
  await expect(page.locator(".library-document")).toHaveCount(1);
  await page.locator(".library-document").click();
  await page.getByRole("button", { name: "미리보기 닫기" }).click();
  await page.evaluate(() => window.scrollTo(0, 0));
  expect(
    (await page.getByRole("navigation", { name: "자료실 경로" }).boundingBox())!
      .height,
  ).toBeLessThan(50);
  await page.screenshot({
    path: "../../local-data/preview/library-folder-desktop.png",
    fullPage: true,
  });
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(libraryNavigation).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    expect(
      (await page
        .getByRole("navigation", { name: "자료실 경로" })
        .boundingBox())!.height,
    ).toBeLessThan(150);
  }
  await page.screenshot({
    path: "../../local-data/preview/library-folder-mobile.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 1800, height: 1100 });
  await page
    .getByRole("navigation", { name: "자료실 경로" })
    .getByRole("button", { name: "행사 기록", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "준비 자료 폴더 열기" }),
  ).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await (
    await openLibraryYearPicker(page)
  )
    .getByRole("button", { name: /2025년/ })
    .click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(organization).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await organization.click();
  await page.getByRole("button", { name: "행사 기록 폴더 열기" }).click();
  await page.getByRole("button", { name: "준비 자료 폴더 열기" }).click();
  await expect(page.locator(".library-document")).toContainText("행사 안내문");
  await page
    .getByRole("navigation", { name: "자료실 경로" })
    .getByRole("button", { name: "단체 공유", exact: true })
    .click();
  await page.getByRole("textbox", { name: "자료 검색" }).fill("준비 자료");
  await page.getByRole("button", { name: "검색 적용" }).click();
  await expect(
    page.getByRole("button", { name: "행사 안내문 자료 열기" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "준비 자료 폴더 열기" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "행사 안내문 자료 열기" }).click();
  await expect(page.getByRole("dialog")).toContainText("가상 행사 안내");
});

test("올해 자료 카드에 업로드한 이미지 원본 비율의 표지가 표시된다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1450, height: 950 });
  await setupLibrary(page);
  const image = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 120;
    canvas.height = 180;
    const context = canvas.getContext("2d")!;
    context.fillStyle = "#15394c";
    context.fillRect(0, 0, 120, 180);
    return canvas.toDataURL("image/png").split(",")[1];
  });
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "가상 포스터.png",
    mimeType: "image/png",
    buffer: Buffer.from(image, "base64"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const card = page.getByRole("button", { name: "가상 포스터 자료 열기" });
  const preview = card.locator("img.library-cover-image");
  await expect(preview).toHaveJSProperty("naturalWidth", 120);
  await expect(preview).toHaveJSProperty("naturalHeight", 180);
  await expect(preview).toBeVisible();
  await expect(card.locator(".library-cover-paper")).toHaveCount(0);
  await expect(preview).toHaveCSS("object-fit", "contain");
  await card.click();
  await expect(
    page.getByRole("dialog").getByRole("img", { name: "1페이지" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "파일 정보", exact: true }),
  ).toHaveCount(0);
});

test("역할 없는 사용자가 개인 폴더에 등록하고 모바일에서 PDF 페이지를 넘긴다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, "staff-demo");
  const headers = { origin: new URL(page.url()).origin };
  const credentials = { identifier: "20260015", password: "abcd123!" };
  const registered = await page.request.post("/api/users", {
    headers,
    data: {
      ...credentials,
      name: "가상 PDF 열람 계정",
      email: "pdf-reader@demo.invalid",
      phone: "010-0000-0015",
      unit_ids: ["council"],
    },
  });
  expect(registered.status()).toBe(201);
  const { id } = await registered.json();
  const outbox = await page.request.get("/api/invitations/outbox");
  expect(outbox.ok()).toBeTruthy();
  const invitation = (await outbox.json()).messages.find(
    (message: { user_id: string; link: string }) => message.user_id === id,
  );
  expect(invitation).toBeDefined();
  const token = new URLSearchParams(new URL(invitation.link).hash.slice(1)).get(
    "invite",
  );
  expect(
    (
      await page.request.post("/api/invitations/accept", {
        headers,
        data: { token },
      })
    ).ok(),
  ).toBeTruthy();
  expect(
    (
      await page.request.post("/api/auth/login", { headers, data: credentials })
    ).ok(),
  ).toBeTruthy();
  await page.reload();
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  const council = page
    .getByRole("region", { name: "단체별 자료실" })
    .getByRole("button", { name: "학과협의회", exact: true });
  await expect(council).toContainText("개인 보관");
  await council.click();
  await page.getByRole("button", { name: "＋ 새 폴더", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("폴더 이름").fill("개인 PDF");
  await expect(dialog.locator(".form-note")).toContainText("개인 보관");
  await dialog.getByRole("button", { name: "폴더 만들기" }).click();
  await expect(dialog).not.toBeVisible();

  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 500] >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 300] >>",
  ];
  let pdf = "%PDF-1.4\n";
  const offsets = objects.map((body, index) => {
    const offset = pdf.length;
    pdf += `${index + 1} 0 obj\n${body}\nendobj\n`;
    return `${String(offset).padStart(10, "0")} 00000 n \n`;
  });
  const xref = pdf.length;
  pdf += `xref\n0 5\n0000000000 65535 f \n${offsets.join("")}trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  await expect(dialog.getByLabel("열람 대상")).toHaveValue("private");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "가상 PDF.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from(pdf),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await page.getByRole("button", { name: "가상 PDF 자료 열기" }).click();
  await expect(dialog.getByRole("img", { name: "1페이지" })).toHaveJSProperty(
    "naturalWidth",
    960,
  );
  const reader = dialog.getByRole("region", { name: "파일 내용" });
  const view = await reader.boundingBox();
  expect(view).not.toBeNull();
  const x = view!.x + view!.width / 2;
  const start = view!.y + view!.height * 0.88;
  const end = view!.y + view!.height * 0.12;
  await page.mouse.move(x, start);
  await page.mouse.down();
  await page.mouse.move(x, end, { steps: 10 });
  await page.mouse.up();
  await expect(dialog.getByRole("img", { name: "2페이지" })).toBeInViewport();
  await expect(dialog.getByRole("img", { name: "1페이지" })).toBeInViewport();
  // Both short test pages fit the width-fitted view at once; the drag must not break that.
  await page.mouse.wheel(0, -view!.height * 2);
  await expect(dialog.getByText("1 / 2", { exact: true })).toBeVisible();

  await dialog.getByRole("button", { name: "다음 페이지" }).click();
  await expect(dialog.getByRole("img", { name: "2페이지" })).toHaveJSProperty(
    "naturalWidth",
    1600,
  );
  await expect(
    dialog.getByRole("button", { name: "다음 페이지" }),
  ).toBeDisabled();
  await dialog.getByRole("button", { name: "확대", exact: true }).click();
  await expect(dialog.getByText("2 / 2", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "화면 맞춤" }).click();
  await dialog.getByRole("button", { name: "이전 페이지" }).click();
  await expect(dialog.getByText("1 / 2", { exact: true })).toBeVisible();

  const touch = await page.context().newCDPSession(page);
  try {
    await touch.send("Emulation.setTouchEmulationEnabled", { enabled: true });
    await touch.send("Input.dispatchTouchEvent", {
      type: "touchStart",
      touchPoints: [{ x, y: start }],
    });
    for (let step = 1; step <= 8; step++) {
      await touch.send("Input.dispatchTouchEvent", {
        type: "touchMove",
        touchPoints: [{ x, y: start + ((end - start) * step) / 8 }],
      });
    }
    await touch.send("Input.dispatchTouchEvent", {
      type: "touchEnd",
      touchPoints: [],
    });
    await expect(dialog.getByText("2 / 2", { exact: true })).toBeVisible();
  } finally {
    await touch.send("Emulation.setTouchEmulationEnabled", { enabled: false });
    await touch.detach();
  }

  // On a wide screen the page rail appears; a thumbnail jumps to its page.
  await page.setViewportSize({ width: 1440, height: 900 });
  const rail = dialog.getByRole("navigation", { name: "페이지 목록" });
  await expect(rail.getByRole("button")).toHaveCount(2);
  await rail.getByRole("button", { name: "1페이지로 이동" }).click();
  await expect(dialog.getByText("1 / 2", { exact: true })).toBeVisible();
  await rail.getByRole("button", { name: "2페이지로 이동" }).click();
  await expect(dialog.getByText("2 / 2", { exact: true })).toBeVisible();
  await expect(
    rail.getByRole("button", { name: "2페이지로 이동" }),
  ).toHaveAttribute("aria-current", "page");
  // Download and close sit together at the top right, close last.
  const download = await dialog
    .getByRole("button", { name: "다운로드", exact: true })
    .boundingBox();
  const close = await dialog
    .getByRole("button", { name: "미리보기 닫기" })
    .boundingBox();
  expect(close!.x).toBeGreaterThan(download!.x);
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
});

test("관리자가 파일을 폴더에 놓고 상위 폴더나 최상위로 다시 이동한다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1600, height: 1000 });
  const org = await setupLibrary(page);
  const headers = { origin: new URL(page.url()).origin };
  const foldersPath = "/api/documents/folders";
  const location = {
    org_id: org.id,
    academic_year: 2025,
    audience: "organization",
  };
  const parentResponse = await page.request.post(foldersPath, {
    headers,
    data: { ...location, name: "행사 자료" },
  });
  expect(parentResponse.ok()).toBeTruthy();
  const parent = await parentResponse.json();
  const childResponse = await page.request.post(foldersPath, {
    headers,
    data: { ...location, name: "회의 기록", parent_id: parent.id },
  });
  expect(childResponse.ok()).toBeTruthy();
  const child = await childResponse.json();
  const home = await openLibraryYearPicker(page);
  await home.getByLabel("열어볼 연도").fill("2025");
  await home.getByRole("button", { name: "열기", exact: true }).click();
  await page.getByRole("button", { name: new RegExp(org.name) }).click();
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "가상 회의록.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("synthetic minutes"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const file = page.getByRole("button", { name: "가상 회의록 자료 열기" });
  const parentCard = page.getByRole("button", { name: "행사 자료 폴더 열기" });
  const childCard = page.getByRole("button", { name: "회의 기록 폴더 열기" });
  const path = page.getByRole("navigation", { name: "자료실 경로" });
  const root = path.getByRole("button", { name: "단체 공유", exact: true });
  const parentCrumb = path.getByRole("button", {
    name: "행사 자료",
    exact: true,
  });

  await page.getByRole("button", { name: "카드 보기", exact: true }).click();
  await expect(file).toHaveAttribute("draggable", "true");
  await file.dragTo(parentCard);
  await expect(file).toHaveCount(0);
  await parentCard.click();
  await expect(file).toBeVisible();
  await file.dragTo(childCard);
  await expect(file).toHaveCount(0);
  await childCard.click();
  await expect(file).toBeVisible();
  await file.dragTo(parentCrumb);
  await expect(file).toHaveCount(0);
  await parentCrumb.click();
  await expect(file).toBeVisible();
  await file.dragTo(root);
  await expect(file).toHaveCount(0);
  await root.click();

  // A narrower share ("해당 담당 범위", like a council-officer share) also goes into a shared
  // folder, here dropped on the sidebar folder tree, and keeps its own readers.
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  await dialog.getByLabel("열람 대상").selectOption("unit");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "가상 범위 자료.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("synthetic narrow share"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const narrow = page.getByRole("button", { name: "가상 범위 자료 자료 열기" });
  const treeParent = page
    .getByRole("navigation", { name: "폴더 트리" })
    .getByRole("button", { name: "행사 자료", exact: true });
  await expect(narrow).toHaveAttribute("draggable", "true");
  await narrow.dragTo(treeParent);
  await expect(narrow).toHaveCount(0);
  await parentCard.click();
  await expect(narrow).toBeVisible();
  const moved = (
    await (
      await page.request.get(
        `/api/documents?academic_year=2025&org_id=${org.id}&folder_id=${parent.id}`,
      )
    ).json()
  ).items.find((row: { title: string }) => row.title === "가상 범위 자료");
  expect(moved.audience).toBe("unit");
  await root.click();

  // Move with the selection bar's folder picker (the side panel is gone).
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel("가상 회의록 선택").check();
  await page
    .getByRole("toolbar", { name: "선택한 자료" })
    .getByRole("button", { name: "폴더로 옮기기", exact: true })
    .click();
  await page
    .getByRole("dialog", { name: "옮길 폴더 고르기" })
    .getByRole("button", { name: "행사 자료 / 회의 기록", exact: true })
    .click();
  await expect(file).toHaveCount(0);
  const saved = await page.request.get(`/api/documents?folder_id=${child.id}`);
  expect((await saved.json()).items).toMatchObject([
    {
      title: "가상 회의록",
      current_version: 1,
      revision: 6,
      audience: "organization",
    },
  ]);
});

test("개인 보관 파일·폴더는 다른 담당자에게 숨기고 명시적으로 공유한 파일만 공개한다", async ({
  page,
}) => {
  await login(page, "student-vice");
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  // A personal folder is made inside the organization's personal storage.
  await page
    .getByRole("region", { name: "단체별 자료실" })
    .getByRole("button", { name: "학과협의회", exact: true })
    .click();
  await page
    .getByRole("group", { name: "자료 보관함" })
    .getByRole("button", { name: "개인 보관", exact: true })
    .click();
  await page.getByRole("button", { name: "＋ 새 폴더", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("폴더 이름").fill("나의 가상 준비 폴더");
  await expect(dialog.locator(".form-note")).toContainText("개인 보관");
  await dialog
    .getByRole("button", { name: "폴더 만들기", exact: true })
    .click();
  await expect(dialog).not.toBeVisible();
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  await dialog.getByLabel("자료 제목").fill("나만 보는 가상 메모");
  await expect(dialog.getByLabel("열람 대상")).toHaveValue("private");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "private.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("synthetic personal note"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const mine = (
    await (
      await page.request.get("/api/documents?q=나만 보는 가상 메모")
    ).json()
  ).items[0];
  expect(mine.audience).toBe("private");
  await page.getByRole("button", { name: "로그아웃", exact: true }).click();
  await login(page, "student-chair");
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await expect(
    page
      .locator(".library-document")
      .filter({ hasText: "나만 보는 가상 메모" }),
  ).toHaveCount(0);
  expect(
    (
      await page.request.get(`/api/documents/${mine.id}/versions/1/download`)
    ).status(),
  ).toBe(404);
  const folders = await page.request.get(
    `/api/documents/folders?org_id=council&academic_year=${mine.academic_year}&audience=private`,
  );
  expect(JSON.stringify(await folders.json())).not.toContain(
    "나의 가상 준비 폴더",
  );
  await page.getByRole("button", { name: "로그아웃", exact: true }).click();
  await login(page, "student-vice");
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  await dialog.getByLabel("자료 제목").fill("공유한 가상 메모");
  await dialog.getByLabel("열람 대상").selectOption("organization");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "shared.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("synthetic shared note"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await page.getByRole("button", { name: "로그아웃", exact: true }).click();
  await login(page, "student-rep");
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await expect(
    page.locator(".library-document").filter({ hasText: "공유한 가상 메모" }),
  ).toBeVisible();
  await expect(
    page
      .locator(".library-document")
      .filter({ hasText: "나만 보는 가상 메모" }),
  ).toHaveCount(0);
});

test("선생님의 학과협의회 공유 폴더를 의장·학회장이 보고, 우클릭 삭제해도 파일은 남는다", async ({
  page,
}) => {
  await login(page, "staff-demo");
  const year = new Intl.DateTimeFormat("en", {
    timeZone: "Asia/Seoul",
    year: "numeric",
  }).format(new Date());
  const folder = "가상 공유 검증 폴더";
  const title = "선생님의 가상 학과협의회 공유 파일";
  const library = page.getByRole("button", { name: "자료실", exact: true });
  const openCouncil = async () => {
    await library.click();
    await (
      await openLibraryYearPicker(page)
    )
      .getByRole("button", { name: `${year}년`, exact: true })
      .click();
    await page
      .getByRole("region", { name: "단체별 자료실" })
      .getByRole("button", { name: "학과협의회", exact: true })
      .click();
  };
  await openCouncil();
  await page.getByRole("button", { name: "＋ 새 폴더", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("폴더 이름").fill(folder);
  await dialog.getByRole("radio", { name: "보라" }).check();
  await expect(dialog.locator(".form-note")).toContainText(
    "학과협의회 · 단체 공유",
  );
  await dialog.getByRole("button", { name: "폴더 만들기" }).click();
  await expect(
    page.getByRole("heading", { name: new RegExp(folder) }),
  ).toBeVisible();
  await page.getByRole("button", { name: "＋ 자료 등록", exact: true }).click();
  await expect(dialog.getByLabel("열람 대상")).toHaveValue("organization");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "teacher-shared.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("synthetic council note"),
  });
  await dialog.getByLabel("자료 제목").fill(title);
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(page.getByText(/파일을 등록했습니다.*단체 공유/)).toBeVisible();

  const logout = page.getByRole("button", { name: "로그아웃", exact: true });
  const card = page.getByRole("button", { name: `${folder} 폴더 열기` });
  const file = page.getByRole("button", { name: `${title} 자료 열기` });
  await logout.click();
  await login(page, "student-head");
  await openCouncil();
  await expect(card.locator("svg")).toHaveAttribute(
    "data-folder-color",
    "violet",
  );
  await expect(
    page.getByRole("button", { name: `${folder} 폴더 더보기` }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("checkbox", { name: "하위 폴더의 파일도 보기" }),
  ).toHaveCount(0);
  await card.click();
  await expect(file).toBeVisible();

  await logout.click();
  await login(page, "student-chair");
  await openCouncil();
  await card.click();
  await expect(file).toBeVisible();
  const treeFolder = page
    .getByRole("navigation", { name: "폴더 트리" })
    .getByRole("button", { name: folder, exact: true });
  await treeFolder.click({ button: "right" });
  const remove = page.getByRole("menuitem", { name: "폴더 삭제" });
  // The menu opens on the folder's current color, and a swatch repaints it in place.
  const violet = page.getByRole("menuitemradio", { name: "보라" });
  await expect(violet).toBeFocused();
  await expect(violet).toHaveAttribute("aria-checked", "true");
  await violet.press("Escape");
  await expect(treeFolder).toBeFocused();
  await treeFolder.click({ button: "right" });
  await page.getByRole("menuitemradio", { name: "초록" }).click();
  await expect(page.getByText("폴더 색을 바꿨습니다.")).toBeVisible();
  await expect(treeFolder.locator("svg")).toHaveAttribute(
    "data-folder-color",
    "green",
  );
  await treeFolder.click({ button: "right" });
  await expect(
    page.getByRole("menuitemradio", { name: "초록" }),
  ).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Escape");
  const path = page.getByRole("navigation", { name: "자료실 경로" });
  await path.getByRole("button", { name: "단체 공유", exact: true }).click();
  const now = Date.now();
  await page.clock.install({ time: now });
  await page.clock.pauseAt(now + 1000);
  await card.click({ button: "right" });
  page.once("dialog", (confirm) => confirm.accept());
  await remove.click();
  await expect(card).toHaveCount(0);
  await expect(file).toBeVisible();
  const notice = page.locator(".library-notice");
  await expect(notice.getByRole("status")).toHaveText("폴더를 삭제했습니다.");
  await expect(notice.getByRole("button", { name: "알림 닫기" })).toBeVisible();
  const bounds = (await notice.boundingBox())!;
  const list = (await page.locator(".library-main").boundingBox())!;
  expect(bounds.x + bounds.width / 2).toBeCloseTo(list.x + list.width / 2, 0);
  expect(bounds.width).toBeGreaterThan(300);
  // It floats at the bottom of the screen, not above the files.
  const screen = page.viewportSize()!;
  expect(bounds.y + bounds.height).toBeLessThanOrEqual(screen.height - 12);
  expect(bounds.y + bounds.height).toBeGreaterThan(screen.height - 60);
  await page.clock.runFor(2999);
  await expect(notice).toBeVisible();
  await page.clock.runFor(1);
  await expect(notice).toHaveCount(0);
});

test("자료 등록·다운로드·휴지통 이동과 복원·검색을 카드 메뉴로 처리한다", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const org = await setupLibrary(page);
  await page.getByRole("button", { name: "＋ 자료 등록" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "위치 변경", exact: true }).click();
  await dialog.getByLabel("보관할 담당 범위").selectOption(org.id);
  await dialog.getByLabel("자료 제목").fill("자료실 시연 회의록");
  await dialog.getByLabel("학년도", { exact: true }).fill("2026");
  await dialog.locator("summary").filter({ hasText: "추가 정보" }).click();
  await dialog.getByLabel("자료 종류", { exact: true }).fill("회의록");
  await dialog.getByLabel("폴더 분류").fill("정기 회의");
  await dialog.getByLabel("행사명").fill("가상 행사");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "회의록.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("가상 회의록 v1"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  // The side detail panel was removed (2026-12-12); the card ⋮ menu covers download, trash and restore.
  // New versions and version restore stay covered by the API tests.
  const title = "자료실 시연 회의록";
  const card = page.locator(".library-document").filter({ hasText: title });
  await expect(card).toBeVisible();
  const more = page.getByRole("button", {
    name: `${title} 더보기`,
    exact: true,
  });
  const menu = page.getByRole("menu", { name: `${title} 메뉴` });
  const downloadPromise = page.waitForEvent("download");
  await more.click();
  await menu.getByRole("menuitem", { name: "내려받기", exact: true }).click();
  const downloaded = await downloadPromise;
  expect(downloaded.suggestedFilename()).toBe("회의록.txt");
  expect(await readFile((await downloaded.path())!, "utf8")).toBe(
    "가상 회의록 v1",
  );
  await mkdir("../../local-data/preview", { recursive: true });
  await page.screenshot({
    path: "../../local-data/preview/library-desktop.png",
    fullPage: true,
  });
  page.once("dialog", (confirm) => void confirm.accept());
  await more.click();
  await menu.getByRole("menuitem", { name: "휴지통으로", exact: true }).click();
  await expect(card).toHaveCount(0);
  await page.getByRole("button", { name: "휴지통", exact: true }).click();
  await more.click();
  await expect(menu.getByRole("menuitem")).toHaveText([
    "복원",
    "선택",
    "영구 삭제",
  ]);
  await menu.getByRole("menuitem", { name: "복원", exact: true }).click();
  await expect(page.getByText(`‘${title}’ 자료를 복원했습니다.`)).toBeVisible();
  await page
    .getByRole("button", { name: "자료실 처음으로", exact: true })
    .click();
  await expect(card).toBeVisible();
  await page.getByLabel("자료 검색", { exact: true }).fill("시연 회의록");
  await page.getByRole("button", { name: "검색 적용" }).click();
  await expect(page.locator(".library-document")).toHaveCount(1);
  await page.reload();
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await expect(
    page.locator(".library-document").filter({ hasText: "자료실 시연 회의록" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("저장 후 화면 갱신 실패는 파일을 중복 등록하지 않고 결과만 다시 확인", async ({
  page,
}) => {
  const org = await setupLibrary(page);
  let preparations = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      new URL(request.url()).pathname === "/api/documents/uploads"
    )
      preparations++;
  });
  await page.getByRole("button", { name: "＋ 자료 등록" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "위치 변경", exact: true }).click();
  await dialog.getByLabel("보관할 담당 범위").selectOption(org.id);
  await dialog.getByLabel("자료 제목").fill("재조회 가상 자료");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "retry.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("retry synthetic"),
  });
  await page.route("**/api/documents?*", (route) => route.abort(), {
    times: 1,
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText(
    "화면 갱신을 다시 시도해 주세요",
  );
  await dialog.getByRole("button", { name: "저장 결과 다시 확인" }).click();
  await expect(dialog).not.toBeVisible();
  expect(preparations).toBe(1);
  await expect(
    page.locator(".library-document").filter({ hasText: "재조회 가상 자료" }),
  ).toHaveCount(1);
});

test("마지막 페이지의 자료를 휴지통으로 옮기면 유효한 페이지로 이동", async ({
  page,
}) => {
  const org = await setupLibrary(page);
  const content = Buffer.from("pagination synthetic record");
  const headers = { origin: new URL(page.url()).origin };
  for (let i = 0; i < 21; i++) {
    const prepared = await page.request.post("/api/documents/uploads", {
      headers,
      data: {
        metadata: {
          unit_id: org.id,
          title: `페이지 자료 ${i}`,
          academic_year: 2026,
        },
        filename: "page.txt",
        size: content.length,
        checksum: createHash("sha256").update(content).digest("hex"),
      },
    });
    expect(prepared.ok()).toBeTruthy();
    const session = await prepared.json();
    expect(
      (
        await page.request.put(`/api/documents/uploads/${session.id}/content`, {
          headers,
          data: content,
        })
      ).ok(),
    ).toBeTruthy();
  }
  // Select the year in the left menu and the organization in the main view.
  await (
    await openLibraryYearPicker(page)
  )
    .getByRole("button", { name: "2026년", exact: true })
    .click();
  await page
    .getByRole("region", { name: "단체별 자료실" })
    .getByRole("button", { name: org.name, exact: true })
    .click();
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.locator(".library-document")).toHaveCount(1);
  await page.locator(".library-card-grid li").first().hover();
  await page
    .getByRole("button", { name: /더보기$/ })
    .first()
    .click();
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("menuitem", { name: "휴지통으로", exact: true }).click();
  await expect(page.locator(".library-pagination")).toContainText("1 / 1");
  await expect(page.locator(".library-document")).toHaveCount(20);
});

test("모바일에서 선생님은 새 단체 자료실을 바로 쓰고 ‘전체’로 단체마다 폴더를 만든다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  // The teacher manages every organization: a new one works at once, with no scope step.
  const org = await setupLibrary(page);
  const nav = page.getByRole("navigation", { name: "주 메뉴" });
  await expect(
    nav.getByRole("button", { name: "관리자 설정", exact: true }),
  ).toHaveCount(0);
  const fileCard = page
    .locator(".library-document")
    .filter({ hasText: "모바일 가상 자료" });
  await page.getByRole("button", { name: "＋ 자료 등록" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "위치 변경", exact: true }).click();
  await dialog.getByLabel("보관할 담당 범위").selectOption(org.id);
  await dialog.getByLabel("자료 제목").fill("모바일 가상 자료");
  await dialog.getByLabel("열람 대상").selectOption("organization");
  await dialog.getByLabel("업로드 파일").setInputFiles({
    name: "mobile.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("mobile synthetic record"),
  });
  await dialog.getByRole("button", { name: "파일 등록", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await expect(fileCard).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "../../local-data/preview/library-mobile.png",
    fullPage: true,
  });

  // On the year page a new folder goes to every organization and shows as one folder.
  await page.setViewportSize({ width: 1600, height: 1000 });
  const year = new Intl.DateTimeFormat("en", {
    timeZone: "Asia/Seoul",
    year: "numeric",
  }).format(new Date());
  await page
    .getByRole("navigation", { name: "자료실 경로" })
    .getByRole("button", { name: `${year}년`, exact: true })
    .click();
  await page.getByRole("button", { name: "＋ 새 폴더", exact: true }).click();
  await expect(dialog.getByLabel("보관 단체")).toHaveCount(0);
  await expect(dialog.locator(".form-note")).toContainText("모든 단체(");
  const name = `가상 전체 폴더 ${Date.now()}`;
  await dialog.getByLabel("폴더 이름").fill(name);
  await dialog.getByRole("button", { name: "폴더 만들기" }).click();
  await expect(dialog).not.toBeVisible();
  const folders: { name: string; org_id: string }[] = await (
    await page.request.get(`/api/documents/folders?academic_year=${year}`)
  ).json();
  const copies = new Set(
    folders.filter((f) => f.name === name).map((f) => f.org_id),
  ).size;
  expect(copies).toBeGreaterThan(4);
  const group = page.getByRole("button", {
    name: `${name} 폴더 열기`,
    exact: true,
  });
  await expect(group).toHaveCount(1);
  await expect(group).toContainText(`${copies}개 단체`);

  // Any shared file dragged onto it goes into its own organization's folder of that name.
  await expect(fileCard).toBeVisible();
  await fileCard.dragTo(group);
  await expect(fileCard).toHaveCount(0);
  await group.click();
  await expect(
    page.getByRole("navigation", { name: "자료실 경로" }),
  ).toContainText(name);
  await expect(fileCard).toBeVisible();
  const filed = (
    await (
      await page.request.get(
        `/api/documents?academic_year=${year}&org_id=${org.id}`,
      )
    ).json()
  ).items.find((row: { title: string }) => row.title === "모바일 가상 자료");
  const home = folders.find((f) => f.name === name && f.org_id === org.id) as
    { id: string } | undefined;
  expect(filed.folder_id).toBe(home?.id);
});
