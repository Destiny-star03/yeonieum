import { expect, type Page } from "@playwright/test";
export { test, expect } from "@playwright/test";
export async function login(page: Page, identifier: string) {
  await page.goto("/");
  await page.getByLabel("시연 계정").selectOption(identifier);
  await page.getByRole("button", { name: "업무 공간으로 들어가기" }).click();
  await expect(
    page.getByRole("heading", { name: /님, 환영합니다\.$/, level: 1 }),
  ).toBeVisible();
}

export async function openLibraryYearPicker(page: Page) {
  const picker = page.getByRole("region", { name: "연도별 자료실" });
  const toggle = picker.getByRole("button", { name: "연도별 자료" });
  if ((await toggle.getAttribute("aria-expanded")) === "false")
    await toggle.click();
  return picker;
}
