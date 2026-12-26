import { existsSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { type Browser, expect, type Page } from "@playwright/test";
import { type AppLocale, type MessageKey, messagesFor } from "@/i18n";

export const PASSWORD = process.env.SYNAPSE_DEMO_PASSWORD ?? "e2e-only-password";
type Role = "admin" | "reviewer" | "member";

export const say = (key: MessageKey, locale: AppLocale = "ja") => messagesFor(locale)[key];

/** One login per person and run, because the API allows five per quarter of an hour. */
export async function signedIn(browser: Browser, role: Role, locale: AppLocale = "ja"): Promise<Page> {
  const path = `test-results/.auth-${role}.json`;
  const saved = existsSync(path);
  const context = await browser.newContext({ storageState: saved ? path : undefined });
  const page = await context.newPage();
  if (!saved) {
    await page.goto(`/${locale}/login`);
    await logIn(page, role, locale);
    await expect(page.getByRole("heading", { level: 1, name: say("nav.dashboard", locale) })).toBeVisible();
    await context.storageState({ path });
  }
  return page;
}

export async function logIn(page: Page, role: Role, locale: AppLocale = "ja") {
  await page.getByLabel(say("login.email", locale)).fill(`${role}@demo.synapse.example`);
  await page.getByLabel(say("login.password", locale)).fill(PASSWORD);
  await page.getByRole("button", { name: say("login.submit", locale) }).click();
}

export async function open(page: Page, path: string) {
  await page.goto(path);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.locator(".loading")).toHaveCount(0);
}

export async function checkAccessibility(page: Page) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`)).toEqual([]);
}

/** Opens a decision in the review page, found by its exact title. */
export async function openForReview(page: Page, title: string) {
  await page.goto("/ja/review");
  for (;;) {
    await expect(page.locator(".loading")).toHaveCount(0);
    const link = page.getByRole("link", { name: title, exact: true });
    if (await link.count()) {
      await link.click();
      break;
    }
    const from = await page.getByRole("table").innerText();
    await page.getByRole("button", { name: say("pager.next") }).click();
    await expect.poll(() => page.getByRole("table").innerText()).not.toBe(from);
  }
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
}
