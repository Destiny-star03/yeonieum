import { createHash } from "node:crypto";
import { expect, login, test } from "../../apps/web/tests/browser-fixtures";

test("AI 자료 찾기가 자료가 있는지 알려 주고 내용을 요약한다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await login(page, "student-chair");
  const origin = new URL(page.url()).origin;
  const headers = { Origin: origin };
  const title = "가상 봉사활동 참가 안내";
  const content = Buffer.from(
    [
      "가상 봉사활동 참가 안내",
      "가상 봉사활동 참가 신청서는 행사 5일 전까지 학생회실에 제출합니다.",
      "봉사 시간은 활동을 마친 다음 주에 일괄 인정합니다.",
    ].join("\n"),
  );
  const prepared = await page.request.post("/api/documents/uploads", {
    headers,
    data: {
      metadata: {
        unit_id: "software",
        title,
        academic_year: 2026,
        audience: "unit",
      },
      filename: "volunteer.txt",
      size: content.length,
      checksum: createHash("sha256").update(content).digest("hex"),
    },
  });
  expect(prepared.status()).toBe(201);
  const { id } = await prepared.json();
  const stored = await page.request.put(
    `/api/documents/uploads/${id}/content`,
    { headers, data: content },
  );
  expect(stored.ok()).toBe(true);

  await page.getByRole("button", { name: "AI 자료 찾기", exact: true }).click();
  await expect(
    page.getByRole("heading", { level: 1, name: "AI 자료 찾기" }),
  ).toBeVisible();
  // E2E runs with YEONIEUM_AI=0: the summary is built from the file's own sentences.
  await expect(page.getByText("AI 요약이 꺼져 있습니다")).toBeVisible();

  const conversation = page.getByRole("log", { name: "질문과 답변" });
  await page
    .getByRole("textbox", { name: "질문 입력" })
    .fill("봉사활동 참가 신청 자료 있어?");
  await page.getByRole("button", { name: "보내기" }).click();
  await expect(conversation.getByText(/네, 관련 자료가 \d+건/)).toBeVisible();
  const card = conversation.getByRole("article", { name: `${title} 요약` });
  await expect(card.getByRole("heading", { name: title })).toBeVisible();
  await expect(card.getByText(/행사 5일 전까지/).first()).toBeVisible();
  await expect(card.getByText(/본문에서 관련 문장을 골라/)).toBeVisible();
  await expect(card.getByRole("link", { name: "원본 받기" })).toHaveAttribute(
    "href",
    /\/versions\/1\/download$/,
  );

  await page.setViewportSize({ width: 320, height: 750 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(320);

  await page
    .getByRole("textbox", { name: "질문 입력" })
    .fill("체육대회 경품 목록 있어?");
  await page.getByRole("button", { name: "보내기" }).click();
  await expect(conversation.getByText(/에 관한 자료를 찾지/)).toBeVisible();

  await card.getByRole("button", { name: "자료실에서 열기" }).click();
  await expect(
    page.getByRole("dialog", { name: new RegExp(title) }),
  ).toBeVisible();
});
