import { createHash } from "node:crypto";
import type { Page } from "@playwright/test";
import { expect, login, test } from "../../apps/web/tests/browser-fixtures";

async function switchAccount(page: Page, identifier: string) {
  const origin = new URL(page.url()).origin;
  const response = await page.request.post("/api/auth/login", {
    headers: { origin },
    data: { identifier, password: "Yeonieum-demo-2026!" },
  });
  expect(response.ok()).toBeTruthy();
  await page.reload();
}

test("인수인계를 메일처럼 써서 자료를 첨부해 보내고, 받은 사람이 내려받아 확인한다", async ({
  page,
}) => {
  await login(page, "student-vice");
  const vice = await (await page.request.get("/api/me")).json();
  await switchAccount(page, "student-chair");
  const origin = new URL(page.url()).origin;
  const title = "가상 축제 운영 안내";
  const content = Buffer.from("가상 축제 운영 안내: 부스 배치와 물품 목록");
  const prepared = await page.request.post("/api/documents/uploads", {
    headers: { Origin: origin },
    data: {
      metadata: {
        unit_id: "software",
        title,
        academic_year: 2026,
        audience: "unit",
      },
      filename: "festival.txt",
      size: content.length,
      checksum: createHash("sha256").update(content).digest("hex"),
    },
  });
  expect(prepared.status()).toBe(201);
  const { id } = await prepared.json();
  expect(
    (
      await page.request.put(`/api/documents/uploads/${id}/content`, {
        headers: { Origin: origin },
        data: content,
      })
    ).ok(),
  ).toBe(true);

  await page.getByRole("button", { name: "인수인계", exact: true }).click();
  await page.getByRole("button", { name: "새 인수인계 쓰기" }).click();
  const compose = page.getByRole("form", { name: "새 인수인계" });
  if (await compose.getByLabel("단체").count())
    await compose.getByLabel("단체").selectOption({ label: "학과협의회" });
  await compose.getByLabel("받는 사람").selectOption(vice.id);
  await compose.getByLabel("제목").fill("가상 축제 업무 인계");
  await compose
    .getByLabel("내용")
    .fill("축제 운영 안내를 보냅니다.\n부스 배치는 다음 주까지 확정해 주세요.");
  await compose.getByRole("button", { name: "자료실에서 첨부" }).click();
  await compose
    .getByRole("searchbox", { name: "첨부할 자료 검색" })
    .fill("축제");
  await compose.getByRole("checkbox", { name: new RegExp(title) }).check();
  await expect(
    compose.getByRole("button", { name: `${title} 첨부 빼기` }),
  ).toBeVisible();
  await compose.getByLabel("할 일 입력").fill("부스 배치 확정");
  await compose.getByLabel("할 일 입력").press("Enter");
  await compose.getByRole("button", { name: "보내기" }).click();
  await expect(page.getByText("인수인계를 보냈습니다.")).toBeVisible();
  const sent = page.getByRole("region", { name: "보낸 인수인계 목록" });
  await expect(
    sent.getByRole("button", { name: /가상 축제 업무 인계/ }),
  ).toContainText("첨부 1");

  await switchAccount(page, "student-vice");
  await page.setViewportSize({ width: 390, height: 850 });
  await page.getByRole("button", { name: "인수인계", exact: true }).click();
  const inbox = page.getByRole("region", { name: "받은 인수인계 목록" });
  await inbox
    .getByRole("button", { name: /읽지 않음 가상 축제 업무 인계/ })
    .click();
  const letter = page.getByRole("article", { name: "가상 축제 업무 인계" });
  await expect(
    letter.getByText("부스 배치는 다음 주까지 확정해 주세요."),
  ).toBeVisible();
  const download = page.waitForEvent("download");
  await letter.getByRole("link", { name: `${title} 내려받기` }).click();
  expect((await download).suggestedFilename()).toBe("festival.txt");
  await expect(
    letter.getByRole("button", { name: "인수인계 완료" }),
  ).toBeDisabled();
  await letter.getByRole("button", { name: `${title} 확인` }).click();
  await letter.getByRole("button", { name: "부스 배치 확정 확인" }).click();
  await letter.getByRole("button", { name: "인수인계 완료" }).click();
  await expect(page.getByText("인수인계를 완료했습니다.")).toBeVisible();
  await expect(letter.getByText(/인수 완료 ·/)).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
});
