import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("keyboard triage, approve -> writeback -> live status and Four-Eyes flow", async ({ page }) => {
  await page.goto("/");

  // Help modal open/close via keyboard
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();

  // Tenant Alfa starts with case-alfa-01 (SLA 25m, R$ 15.000,00 Four-Eyes) then case-alfa-02 (SLA 45m, R$ 4.200,00)
  // Move to standard case with 'j' and approve with 'a' -> Confirmado ERP
  await page.keyboard.press("j");
  await page.keyboard.press("a");
  const stdPill = page.getByTestId("case-row-case-alfa-02").getByTestId("case-status-pill");
  await expect(stdPill).toContainText("Confirmado ERP", { timeout: 5_000 });

  // Move back to Four-Eyes case with 'k' and approve 1st stage as approver-1
  await page.keyboard.press("k");
  await page.keyboard.press("a");
  const dualPill = page.getByTestId("case-row-case-alfa-01").getByTestId("case-status-pill");
  await expect(dualPill).toContainText("Aguardando 2ª Alçada");

  // Duplicate approval by same actor is blocked
  await page.keyboard.press("a");
  await expect(page.getByTestId("feedback-banner")).toContainText("2º aprovador deve ser distinto");

  // Switch to approver-2 and complete Four-Eyes -> Confirmado ERP
  await page.getByLabel("Identidade OIDC / Papel RBAC").selectOption("approver-2");
  await page.getByTestId("approve-button").click();
  await expect(dualPill).toContainText("Confirmado ERP", { timeout: 5_000 });

  // Verify audit trail records
  await page.getByRole("button", { name: /Auditoria SHA-256/ }).click();
  await expect(page.getByText("action.approved").first()).toBeVisible();
});

test("WCAG 2.2 AA accessibility audit reports 0 violations", async ({ page }) => {
  await page.goto("/");
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  expect(results.violations).toEqual([]);
});

test("notebook 1366x768 viewport has zero horizontal overflow", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/");
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
  );
  expect(overflow).toBe(true);
});
