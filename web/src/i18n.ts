import en from "@/messages/en.json";
import ja from "@/messages/ja.json";

export const locales = ["ja", "en"] as const;
export type AppLocale = (typeof locales)[number];
export const defaultLocale: AppLocale = "ja";

export type MessageKey = keyof typeof ja;

// `en` must have exactly the keys of `ja`; a missing key is a type error.
const catalogs: Record<AppLocale, Record<MessageKey, string>> = { ja, en };

export function isLocale(value: string | undefined): value is AppLocale {
  return locales.some((l) => l === value);
}

export function isMessageKey(value: string): value is MessageKey {
  return Object.hasOwn(ja, value);
}

export function messagesFor(locale: AppLocale): Record<MessageKey, string> {
  return catalogs[locale];
}
