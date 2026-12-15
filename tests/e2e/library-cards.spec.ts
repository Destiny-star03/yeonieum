import { createHash } from "node:crypto";
import type { Page } from "@playwright/test";
import {
  expect,
  login,
  test,
  openLibraryYearPicker,
} from "../../apps/web/tests/browser-fixtures";

async function uploadText(page: Page, title: string, folderId?: string) {
  const headers = { Origin: new URL(page.url()).origin };
  const content = Buffer.from(`${title} 가상 본문`);
  const prepared = await page.request.post("/api/documents/uploads", {
    headers,
    data: {
      metadata: {
        unit_id: "software",
        title,
        academic_year: new Date().getFullYear(),
        audience: "organization",
        folder_id: folderId ?? null,
      },
      filename: `${title}.txt`,
      size: content.length,
      checksum: createHash("sha256").update(content).digest("hex"),
    },
  });
  expect(prepared.status()).toBe(201);
  const { id } = await prepared.json();
  const stored = await page.request.put(
    `/api/documents/uploads/${id}/content`,
    {
      headers,
      data: content,
    },
  );
  expect(stored.ok()).toBe(true);
  return (await stored.json()).id as string;
}

test("자료 카드를 즐겨찾기하고 여러 개 골라 한 번에 정리하며 폴더 트리로 이동한다", async ({
  page,
}) => {
  await login(page, "student-chair");
  const stamp = Date.now();
  const first = `카드 가상 자료 A ${stamp}`;
  const second = `카드 가상 자료 B ${stamp}`;
  await uploadText(page, first);
  await uploadText(page, second);
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  const grid = page.locator(".library-card-grid");
  const year = `${new Date().getFullYear()}년`;
  const showYear = async () => {
    const picker = await openLibraryYearPicker(page);
    await picker.getByRole("button", { name: year, exact: true }).click();
  };
  // Earlier tests leave many files in the shared test DB; search for this test's own files so paging never hides them.
  const showMine = async () => {
    await showYear();
    await page.getByLabel("자료 검색", { exact: true }).fill(String(stamp));
    await page.getByRole("button", { name: "검색 적용", exact: true }).click();
  };
  await showMine();
  await expect(
    grid.getByRole("button", { name: `${first} 자료 열기` }),
  ).toBeVisible();

  // Star one card; it shows up under 즐겨찾기 and leaves it when unstarred.
  const favoriteSaved = page.waitForResponse(
    (response) =>
      response.url().endsWith("/favorite") &&
      response.request().method() === "POST",
  );
  await grid
    .getByRole("button", { name: `${first} 즐겨찾기`, exact: true })
    .click();
  expect((await favoriteSaved).ok()).toBeTruthy();
  await expect(
    grid.getByRole("button", { name: `${first} 즐겨찾기 해제`, exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page
    .getByRole("button", { name: "즐겨찾기", exact: true })
    .first()
    .click();
  await expect(
    page.getByRole("heading", { level: 2, name: /즐겨찾기/ }),
  ).toBeVisible();
  await expect(grid.locator(".library-document")).toHaveCount(1);
  await grid
    .getByRole("button", { name: `${first} 즐겨찾기 해제`, exact: true })
    .click();
  await expect(grid.locator(".library-document")).toHaveCount(0);
  await expect(page.getByText("즐겨찾기한 자료가 없습니다")).toBeVisible();

  // Pick two cards with the circles and move them to the trash together.
  await showMine();
  await grid.getByLabel(`${first} 선택`).check();
  await grid.getByLabel(`${second} 선택`).check();
  const bar = page.getByRole("toolbar", { name: "선택한 자료" });
  await expect(bar).toContainText("2개 선택");
  await expect(bar.getByRole("button").last()).toHaveAccessibleName(
    "선택 해제",
  );
  // While picking, a click on a card toggles it instead of opening it.
  await grid.getByRole("button", { name: `${second} 자료 열기` }).click();
  await expect(bar).toContainText("1개 선택");
  await grid.getByLabel(`${second} 선택`).check();
  page.once("dialog", (dialog) => void dialog.accept());
  await bar.getByRole("button", { name: "휴지통으로", exact: true }).click();
  await expect(
    page.getByText("2개 자료를 휴지통으로 옮겼습니다."),
  ).toBeVisible();
  await expect(
    grid.getByRole("button", { name: `${first} 자료 열기` }),
  ).toHaveCount(0);
  await expect(bar).toHaveCount(0);

  // The ⋮ menu restores a file from the trash (there is no side detail panel any more).
  await page.getByRole("button", { name: "휴지통", exact: true }).click();
  await grid
    .getByRole("button", { name: `${first} 더보기`, exact: true })
    .click();
  const menu = page.getByRole("menu", { name: `${first} 메뉴` });
  await expect(menu.getByRole("menuitem")).toHaveText([
    "복원",
    "선택",
    "영구 삭제",
  ]);
  await menu.getByRole("menuitem", { name: "복원", exact: true }).click();
  await expect(page.getByText(`‘${first}’ 자료를 복원했습니다.`)).toBeVisible();
  await page.getByRole("button", { name: "알림 닫기" }).click();
  await expect(page.locator(".library-notice")).toHaveCount(0);

  // In the trash, picked files can be deleted for good; the bottom notice counts them.
  await grid.getByLabel(`${second} 선택`).check();
  await expect(bar.getByRole("button", { name: "휴지통으로" })).toHaveCount(0);
  page.once("dialog", (dialog) => {
    expect(dialog.message()).toContain("되돌릴 수 없습니다");
    void dialog.accept();
  });
  await bar.getByRole("button", { name: "영구 삭제", exact: true }).click();
  const purged = page.locator(".library-notice");
  await expect(purged.getByRole("status")).toHaveText(
    "1개의 파일이 삭제되었습니다.",
  );
  const screen = page.viewportSize()!;
  expect((await purged.boundingBox())!.y).toBeGreaterThan(screen.height - 90);
  await expect(
    grid.getByRole("button", { name: `${second} 자료 열기` }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "알림 닫기" }).click();
  await showMine();
  await grid
    .getByRole("button", { name: `${first} 더보기`, exact: true })
    .click();
  await expect(
    page.getByRole("menu", { name: `${first} 메뉴` }).getByRole("menuitem"),
  ).toHaveText(["미리보기", "내려받기", "즐겨찾기", "선택", "휴지통으로"]);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("menu")).toHaveCount(0);
  await expect(page.locator(".library-inspector")).toHaveCount(0);

  // Inside an organization the left menu lists its folders as a tree.
  await showYear();
  await page
    .getByRole("region", { name: "단체별 자료실" })
    .getByRole("button", { name: "학과협의회", exact: true })
    .click();
  const tree = page.getByRole("navigation", { name: "폴더 트리" });
  await expect(
    tree.getByRole("button", { name: "단체 공유", exact: true }),
  ).toHaveAttribute("aria-current", "true");
  // Pick a file here and move it into a folder made on the spot from the selection bar.
  await grid.getByLabel(`${first} 선택`).check();
  const pickBar = page.getByRole("toolbar", { name: "선택한 자료" });
  await pickBar
    .getByRole("button", { name: "폴더로 옮기기", exact: true })
    .click();
  const panel = page.getByRole("dialog", { name: "옮길 폴더 고르기" });
  await panel.getByRole("button", { name: "＋ 새 폴더 만들어 옮기기" }).click();
  const folderName = `옮긴 가상 폴더 ${stamp}`;
  const folderDialog = page.getByRole("dialog", { name: "새 폴더 만들기" });
  await folderDialog.getByLabel("폴더 이름").fill(folderName);
  const folderCreated = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/documents/folders") &&
      response.request().method() === "POST",
  );
  await folderDialog
    .getByRole("button", { name: "폴더 만들기", exact: true })
    .click();
  const { id: folderId } = await (await folderCreated).json();
  await expect(
    page.getByText(`1개 자료를 ‘${folderName}’ 폴더로 옮겼습니다.`),
  ).toBeVisible();
  await expect(
    grid.getByRole("button", { name: `${first} 자료 열기` }),
  ).toHaveCount(0);
  const recentTitles = ["가", "나", "다"].map(
    (prefix) =>
      `${prefix} 학생자치기구 정기총회 운영과 안건 공유를 위한 가상 문서`,
  );
  for (const title of recentTitles) await uploadText(page, title, folderId);
  await page.getByRole("button", { name: `${folderName} 폴더 열기` }).click();
  await expect(
    grid.getByRole("button", { name: `${first} 자료 열기` }),
  ).toBeVisible();
  const treeFiles = tree.locator(".library-tree-file");
  const treeTitles = treeFiles.locator(".library-tree-label");
  const newestFirst = [...recentTitles].reverse();
  await expect(treeTitles).toHaveText(newestFirst);

  // The file list can sort and filter the full folder independently of the tree.
  await page.getByLabel("자료 정렬").selectOption("name");
  await page.getByRole("button", { name: "오름차순으로 정렬" }).click();
  await expect(grid.locator(".library-document")).toHaveCount(4);
  await expect(grid.locator(".library-document").first()).toContainText(
    recentTitles[0],
  );
  await expect(treeTitles).toHaveText(newestFirst);
  await page.getByRole("button", { name: "PDF", exact: true }).click();
  await expect(grid.locator(".library-document")).toHaveCount(0);
  await expect(treeTitles).toHaveText(newestFirst);

  await page.setViewportSize({ width: 960, height: 620 });
  await expect(treeFiles.first()).toHaveAttribute("title", newestFirst[0]);
  expect(
    await treeTitles.first().evaluate((title) => ({
      clipped: title.scrollWidth > title.clientWidth,
      overflow: getComputedStyle(title).textOverflow,
      whiteSpace: getComputedStyle(title).whiteSpace,
    })),
  ).toEqual({ clipped: true, overflow: "ellipsis", whiteSpace: "nowrap" });
  const navigation = page.getByRole("navigation", { name: "주 메뉴" });
  // The other-year field is typed, so it shows no up/down arrows.
  const otherYear = page.getByRole("spinbutton", { name: "열어볼 연도" });
  expect(
    await otherYear.evaluate((input) => getComputedStyle(input).appearance),
  ).toBe("textfield");
  // The sidebar still scrolls, but no scrollbar is drawn or takes up width.
  await navigation.hover();
  await page.mouse.wheel(0, 400);
  await expect
    .poll(() => navigation.evaluate((nav) => nav.scrollTop))
    .toBeGreaterThan(0);
  expect(
    await navigation.evaluate((nav) => ({
      verticalOverflow: nav.scrollHeight > nav.clientHeight,
      horizontalOverflow: nav.scrollWidth > nav.clientWidth,
      scrollbarGutter: nav.offsetWidth - nav.clientWidth,
      overflowY: getComputedStyle(nav).overflowY,
    })),
  ).toEqual({
    verticalOverflow: true,
    horizontalOverflow: false,
    scrollbarGutter: 0,
    overflowY: "auto",
  });
  await expect(page.locator(".library-file-rows")).toHaveCount(0);
});

test("휴지통 비우기로 휴지통의 자료를 한 번에 영구 삭제한다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await login(page, "student-chair");
  const headers = { Origin: new URL(page.url()).origin };
  const stamp = Date.now();
  for (const n of [1, 2]) {
    const id = await uploadText(page, `가상 비울 자료 ${stamp}-${n}`);
    const trashed = await page.request.post(`/api/documents/${id}/trash`, {
      headers,
      data: { expected_revision: 1 },
    });
    expect(trashed.ok()).toBe(true);
  }
  await page.getByRole("button", { name: "자료실", exact: true }).click();
  await page
    .getByRole("group", { name: "자료 보관함" })
    .getByRole("button", { name: "휴지통", exact: true })
    .click();
  const empty = page.getByRole("button", {
    name: "휴지통 비우기",
    exact: true,
  });
  await expect(empty).toBeEnabled();
  await expect(
    page.locator(".library-document").filter({ hasText: `${stamp}-1` }),
  ).toBeVisible();
  page.once("dialog", (dialog) => {
    expect(dialog.message()).toContain("모두 영구 삭제");
    void dialog.accept();
  });
  await empty.click();
  await expect(page.locator(".library-notice").getByRole("status")).toHaveText(
    /^\d+개의 파일이 삭제되었습니다\.$/,
  );
  await expect(page.locator(".library-document")).toHaveCount(0);
  await expect(empty).toBeDisabled();
  const left = await (
    await page.request.get("/api/documents?trash=true")
  ).json();
  expect(left.total).toBe(0);
});
