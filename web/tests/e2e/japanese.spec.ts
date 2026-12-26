import { expect, test } from "@playwright/test";
import { openForReview, say, signedIn } from "./helpers";

test("rare kanji and emoji in a quotation are shown whole", async ({ browser }) => {
  const page = await signedIn(browser, "reviewer");
  await openForReview(page, "氏名の異体字をそのまま保存");
  const quote = "氏名と配達メモは、𠮷のような異体字や絵文字😀を含めてそのまま保存する。";
  const mark = page.locator("mark").first();
  await expect(mark).toHaveText(`${say("quote.start")}${quote}${say("quote.end")}`);
  await expect(page.locator("main")).not.toContainText("\ufffd");
});

test("times are Japan time, wherever the browser is", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await page.goto("/ja/dashboard");
  await expect(page.getByText(/\d{4}年\d{1,2}月\d{1,2}日.*JST/).first()).toBeVisible();
});

test("the language can be changed on any page and is announced to the browser", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await page.goto("/ja/explorer");
  await expect(page.locator("html")).toHaveAttribute("lang", "ja");
  await page.getByRole("link", { name: "English" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("heading", { level: 1, name: say("nav.explorer", "en") })).toBeVisible();
});

test("the start page follows the language of the browser", async ({ browser }) => {
  for (const [locale, path] of [["ja-JP", "/ja"], ["en-GB", "/en"], ["fr-FR", "/ja"]]) {
    const context = await browser.newContext({ locale });
    const page = await context.newPage();
    await page.goto("/");
    await expect(page).toHaveURL(new RegExp(`${path}/`));
    await context.close();
  }
});
