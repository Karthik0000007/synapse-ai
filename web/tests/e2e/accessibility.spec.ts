import { expect, test } from "@playwright/test";
import { locales } from "@/i18n";
import { checkAccessibility, open, say, signedIn } from "./helpers";

for (const locale of locales) {
  test(`every page passes the automatic checks (${locale})`, async ({ browser }) => {
    test.setTimeout(180_000);
    const page = await signedIn(browser, "admin");
    const list = async (path: string) => {
      const reply = await page.request.get(`/api/${path}`);
      return ((await reply.json()) as { items: { id: string }[] }).items[0].id;
    };
    const decision = await list("decisions?limit=1");
    const paths = ["dashboard", "ask", "explorer", "review", "documents", "audit", `review/${decision}`,
      `explorer/${decision}`, `graph/${decision}`, `documents/${await list("documents?limit=1")}`];
    for (const path of paths) {
      await test.step(path, async () => {
        await open(page, `/${locale}/${path}`);
        await checkAccessibility(page);
      });
    }
    const visitor = await browser.newContext();
    const login = await visitor.newPage();
    await login.goto(`/${locale}/login`);
    await expect(login.getByRole("heading", { level: 1 })).toBeVisible();
    await checkAccessibility(login);
  });
}

test("everything works with the keyboard alone", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await page.goto("/ja/ask");
  const heading = page.getByRole("heading", { level: 1 });
  await expect(heading).toBeFocused(); // a new page is announced
  await page.keyboard.press("Tab");
  const question = page.getByLabel(say("ask.question"));
  await expect(question).toBeFocused();
  await page.keyboard.type("zzqx");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: say("ask.submit") })).toBeFocused();
  const outline = await page.evaluate(() => {
    const s = getComputedStyle(document.activeElement!);
    return s.outlineStyle !== "none" || s.boxShadow !== "none";
  });
  expect(outline, "the focused control is visible").toBe(true);
  await page.keyboard.press("Enter");
  await expect(page.getByText(say("ask.insufficient"))).toBeVisible();
});

test("the skip link jumps over the menu", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await open(page, "/ja/explorer");
  await page.locator(".skip").focus();
  await expect(page.locator(".skip")).toBeInViewport();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => document.querySelector("#content")!.contains(document.activeElement))).toBe(true);
});

test("pages fit a small phone and 200% zoom without sideways scrolling", async ({ browser }) => {
  const page = await signedIn(browser, "admin");
  await page.setViewportSize({ width: 360, height: 740 });
  for (const path of ["dashboard", "ask", "explorer", "review", "documents"]) {
    await open(page, `/ja/${path}`);
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(extra, path).toBeLessThanOrEqual(0);
  }
});
