import { expect, test } from "@playwright/test";
import { logIn, openForReview, say, signedIn } from "./helpers";

const NEW = "監査ログの保存先をPostgreSQLへ移行";
const OLD = "監査ログの保存先にMongoDBを採用";

test.describe.configure({ mode: "serial" });

test("a visitor logs in and returns to the page they asked for", async ({ page }) => {
  await page.goto("/ja/documents");
  await expect(page).toHaveURL(/\/ja\/login\?next=/);
  await page.getByLabel(say("login.email")).fill("reviewer@demo.synapse.example");
  await page.getByLabel(say("login.password")).fill("wrong-password-1");
  await page.getByRole("button", { name: say("login.submit") }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText(say("error.wrong_email_or_password"));
  await logIn(page, "reviewer");
  await expect(page).toHaveURL(/\/ja\/documents$/);
  await page.getByRole("button", { name: say("nav.logOut") }).click();
  await expect(page).toHaveURL(/\/ja\/login/);
  await page.goto("/ja/documents");
  await expect(page).toHaveURL(/\/ja\/login\?next=/);
});

test("a reviewer approves two decisions and records that one replaced the other", async ({ browser }) => {
  const page = await signedIn(browser, "reviewer");
  for (const title of [OLD, NEW]) {
    await openForReview(page, title);
    await page.getByRole("button", { name: say("review.approve"), exact: true }).click();
    await expect(page.getByText(say("review.approved"))).toBeVisible();
  }
  const proposal = page.getByRole("listitem").filter({ hasText: `「${OLD}」を置き換える` });
  await expect(proposal.getByRole("button", { name: say("supersession.approve") })).toHaveAccessibleDescription(new RegExp(OLD));
  await proposal.getByRole("button", { name: say("supersession.approve") }).click();
  await expect(page.getByText(say("supersession.done"))).toBeVisible();
});

test("a member asks in Japanese and sees the quoted passage", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await page.goto("/ja/ask");
  await page.getByLabel(say("ask.question")).fill("監査ログの保存先をPostgreSQLへ移行した理由は何ですか。");
  await page.getByRole("button", { name: say("ask.submit") }).click();
  const answer = page.getByRole("region", { name: /への回答/ });
  await expect(answer.getByText("監査ログの保存先をPostgreSQLへ移行する。").first()).toBeVisible();
  await expect(answer.locator(".claims").getByText("注文テーブルと同じトランザクションで記録でき")).toBeVisible();
  const cite = answer.locator(".cite").first();
  const target = await cite.getAttribute("href");
  await cite.click();
  await expect(page.locator(`${target} mark`)).toBeInViewport();
  await expect(answer.getByText(say("ask.check"))).toBeVisible();
});

test("the replaced decision stays readable and points to its successor", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await page.goto("/ja/explorer?status=superseded");
  await page.getByRole("link", { name: OLD, exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: OLD })).toBeVisible();
  const history = page.locator(".history li");
  await expect(history).toHaveText([new RegExp(OLD), new RegExp(NEW)]);
  await expect(page.getByText("2022年4月11日").first()).toBeVisible();
});

test("a question without evidence gets an abstention, not a guess", async ({ browser }) => {
  const page = await signedIn(browser, "member");
  await page.goto("/ja/ask");
  await page.getByLabel(say("ask.question")).fill("zzqx qwfp");
  await page.getByRole("button", { name: say("ask.submit") }).click();
  await expect(page.getByText(say("ask.insufficient"))).toBeVisible();
  await expect(page.locator(".claims")).toHaveCount(0);
});
