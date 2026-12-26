import { expect, test } from "@playwright/test";
import { createIntl } from "react-intl";
import { isMessageKey, locales, type MessageKey, messagesFor } from "@/i18n";

/** The arguments of a message. Text inside a plural form is not an argument. */
function names(message: string): string[] {
  const found = new Set<string>();
  let depth = 0;
  for (const [token, name] of message.matchAll(/\{\s*(\w+)\s*(?=[,}])|[{}]/g)) {
    if (token === "}") depth -= 1;
    else {
      if (name && depth % 2 === 0) found.add(name); // 0: message text, 1: argument, 2: plural form
      depth += 1;
    }
  }
  return [...found].sort();
}
const keys = Object.keys(messagesFor("ja")) as MessageKey[];

test("Japanese and English have the same keys and placeholders", () => {
  expect(Object.keys(messagesFor("en")).sort()).toEqual([...keys].sort());
  for (const key of keys) {
    expect(names(messagesFor("en")[key]), key).toEqual(names(messagesFor("ja")[key]));
  }
});

test("every message can be formatted", () => {
  for (const locale of locales) {
    const messages = messagesFor(locale);
    const intl = createIntl({ locale, messages, onError: (e) => { throw e; } });
    for (const key of keys) {
      const values = Object.fromEntries(names(messages[key]).map((n) => [n, 2]));
      expect(intl.formatMessage({ id: key }, values).trim(), `${locale} ${key}`).not.toBe("");
    }
  }
});

test("a code from the API is not mistaken for a built-in property", () => {
  expect(isMessageKey("nav.ask")).toBe(true);
  expect(isMessageKey("constructor")).toBe(false);
});
