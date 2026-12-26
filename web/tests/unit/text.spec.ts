import { expect, test } from "@playwright/test";
import { preferredLocale } from "@/proxy";
import { fitLabel, safeNext } from "@/text";

test("after logging in, only a page of this site can follow", () => {
  expect(safeNext("/ja/review/0190-ab", "ja")).toBe("/ja/review/0190-ab");
  for (const bad of [null, "", "//evil.example", "https://evil.example", "/en/ask", "/ja/../..//x", "/ja/\\evil", "/ja/a?x=//b"]) {
    expect(safeNext(bad, "ja")).toBe("/ja/dashboard");
  }
});

test("the language follows the browser, and is Japanese otherwise", () => {
  expect(preferredLocale("en-GB,en;q=0.9")).toBe("en");
  expect(preferredLocale("en;q=0.4, ja-JP;q=0.8")).toBe("ja");
  expect(preferredLocale("fr, en;q=0.1")).toBe("en");
  for (const none of [null, "", "*", "fr-FR", "en;q=0", ";;,", "jav"]) expect(preferredLocale(none)).toBe("ja");
});

test("a shortened label never cuts a character in half", () => {
  expect(fitLabel("監査ログ")).toBe("監査ログ");
  const cut = fitLabel("𠮷".repeat(40));
  expect(cut).toBe(`${"𠮷".repeat(16)}…`);
  expect(fitLabel(`配達メモ${"👨‍👩‍👧".repeat(30)}`)).toBe(`配達メモ${"👨‍👩‍👧".repeat(12)}…`);
  expect(fitLabel("a".repeat(40))).toHaveLength(32);
});
