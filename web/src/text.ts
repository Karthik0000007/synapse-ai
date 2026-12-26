import type { AppLocale } from "@/i18n";

/** Only a path of this site in this language. Anything else could lead to another site. */
export function safeNext(next: string | null, locale: AppLocale): string {
  return next && new RegExp(`^/${locale}(/[a-z0-9-]+)+$`).test(next) ? next : `/${locale}/dashboard`;
}

/** Shortens by what a reader sees as one character, so 𠮷 and emoji are never cut in half. */
function shorten(label: string, max: number): string {
  const characters = [...new Intl.Segmenter().segment(label)].map((s) => s.segment);
  return characters.length > max ? `${characters.slice(0, max - 1).join("")}…` : label;
}

/** For a box of fixed width. Wide characters take twice the room of narrow ones. */
export function fitLabel(label: string): string {
  return shorten(label, /[\u3000-\u9fff\uff00-\uffef\u{1f000}-\u{3ffff}]/u.test(label) ? 17 : 32);
}
