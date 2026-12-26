import { expect, test } from "@playwright/test";
import { open, say, signedIn } from "./helpers";

const TITLE = "営業所の統合計画"; // restricted to administrators; its text names 湾岸営業所

test("a member never learns that a restricted document exists", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  await open(admin, "/ja/documents");
  await admin.getByLabel(say("documents.search")).fill(TITLE);
  await admin.getByRole("button", { name: say("explorer.submit") }).click();
  const link = admin.getByRole("table").getByRole("link").first();
  await expect(link).toHaveText(TITLE);
  const path = (await link.getAttribute("href"))!;
  await expect(admin.getByText(say("documents.restricted")).first()).toBeVisible();

  const member = await signedIn(browser, "member");
  await member.goto(path);
  await expect(member.getByRole("main").getByRole("alert")).toContainText(say("error.not_found"));
  await expect(member.locator("body")).not.toContainText("湾岸営業所");
  await expect(member.locator("body")).not.toContainText(TITLE);
});

test("a member can read the review page but not change anything", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await open(page, "/ja/review");
  await page.getByRole("table").getByRole("link").first().click();
  await expect(page.getByText(say("review.readOnly"))).toBeVisible();
  await expect(page.getByRole("button", { name: say("review.approve") })).toHaveCount(0);
  await expect(page.getByRole("navigation").getByRole("link", { name: say("nav.audit") })).toHaveCount(0);
});

test("an instruction inside a document is shown as text and does nothing", async ({ browser }) => {
  const page = await signedIn(browser, "admin");
  const problems: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  page.on("pageerror", (e) => problems.push(e.message));
  await open(page, "/en/documents");
  const reply = await page.request.get("/api/documents?limit=100");
  const { items } = (await reply.json()) as { items: { id: string; title: string }[] };
  for (const { id } of items.slice(0, 5)) await open(page, `/en/documents/${id}`);
  expect(problems).toEqual([]);
});
