import { createHash } from "node:crypto";
import { expect, login, test } from "../../apps/web/tests/browser-fixtures";

test("AI 자료 안내가 승인된 원문과 현재 자료 버전을 보여 준다", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 850 });
  // C-26: the teacher in charge approves AI knowledge; the teacher manages every organization.
  await login(page, "staff-demo");
  const origin = new URL(page.url()).origin;
  const headers = { Origin: origin };
  const title = "가상 봉사활동 참가 안내";
  const excerpt =
    "가상 봉사활동 참가 신청서는 행사 5일 전까지 담당자에게 제출합니다.";
  const content = Buffer.from(excerpt);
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

  await page.getByRole("button", { name: "AI 자료 안내", exact: true }).click();
  await expect(
    page.getByRole("heading", { level: 1, name: "AI 자료 안내" }),
  ).toBeVisible();
  await page.getByText("AI 지식 자료 승인", { exact: true }).click();
  await page.getByLabel("자료 선택").selectOption({ label: `${title} · v1` });
  await page.getByLabel("승인할 원문 발췌").fill(excerpt);
  await page.getByLabel("유효 종료일").fill("2099-12-31");
  await page.getByRole("checkbox", { name: /개인정보/ }).check();
  await page.getByRole("button", { name: "발췌문 승인" }).click();
  await expect(page.getByText("발췌문을 승인했습니다.")).toBeVisible();
  await expect(page.getByText(/반영 완료/)).toBeVisible();

  await page
    .getByRole("textbox", { name: "질문 입력" })
    .fill("가상 봉사활동 참가 신청은 언제까지 하나요?");
  await page.getByRole("button", { name: "보내기" }).click();
  const conversation = page.getByRole("log", { name: "질문과 답변" });
  await expect(conversation.getByText(excerpt)).toBeVisible();
  await expect(conversation.getByText(title)).toBeVisible();
  await expect(
    conversation.getByRole("link", { name: "원본 받기" }),
  ).toHaveAttribute("href", /\/versions\/1\/download$/);

  await page.setViewportSize({ width: 320, height: 750 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(320);
  await page.getByRole("button", { name: "승인 취소", exact: true }).click();
  await expect(page.getByText("자료 승인을 취소했습니다.")).toBeVisible();
  await page.getByRole("button", { name: "새 질문 시작" }).click();
  await page
    .getByRole("textbox", { name: "질문 입력" })
    .fill("가상 봉사활동 참가 신청은 언제까지 하나요?");
  await page.getByRole("button", { name: "보내기" }).click();
  await expect(conversation.getByText(/근거를 찾지 못했습니다/)).toBeVisible();
  await expect(
    conversation.getByRole("button", { name: "자료실에서 검색하기" }),
  ).toBeVisible();
});
