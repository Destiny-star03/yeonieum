import { expect, login, test } from "../../apps/web/tests/browser-fixtures";

test("떠 있는 창은 바깥을 누르거나 Esc·닫기로 사라진다", async ({ page }) => {
  await login(page, "student-chair");
  const reminderToggle = page.getByRole("button", { name: /^리마인더 \d+개$/ });
  const reminders = page.getByRole("region", { name: "리마인더" });

  // Outside click closes the reminder popover.
  await reminderToggle.click();
  await expect(reminders).toBeVisible();
  await page.getByRole("heading", { level: 1 }).click();
  await expect(reminders).toHaveCount(0);

  // The ✕ button and Escape close it too; the toggle still toggles.
  await reminderToggle.click();
  await reminders.getByRole("button", { name: "리마인더 닫기" }).click();
  await expect(reminders).toHaveCount(0);
  await reminderToggle.click();
  await page.keyboard.press("Escape");
  await expect(reminders).toHaveCount(0);
  await reminderToggle.click();
  await reminderToggle.click();
  await expect(reminders).toHaveCount(0);

  // The ⚙ view settings dropdown closes on an outside click and on Escape,
  // but stays open while its own checkboxes are changed.
  const settings = page.locator("details.cal-view-settings");
  await page.getByLabel("캘린더 보기 설정").click();
  await expect(settings).toHaveAttribute("open", "");
  await settings.getByRole("checkbox").first().click();
  await expect(settings).toHaveAttribute("open", "");
  await page.getByRole("heading", { level: 1 }).click();
  await expect(settings).not.toHaveAttribute("open", "");
  await page.getByLabel("캘린더 보기 설정").click();
  await page.keyboard.press("Escape");
  await expect(settings).not.toHaveAttribute("open", "");
  // Leave the preference as it was.
  await page.getByLabel("캘린더 보기 설정").click();
  await settings.getByRole("checkbox").first().click();
  await page.keyboard.press("Escape");
});
