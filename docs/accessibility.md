# Accessibility

Target: WCAG 2.2, level AA. This page compares the interface with [freee's accessibility guidelines](https://a11y-guidelines.freee.co.jp) (Ver. 202611.0, checklist 8.0.0), which are based on WCAG 2.1 AA.

**Not done:** no test with a screen reader (NVDA, VoiceOver, PC-Talker) and none by a person with a disability. Automatic checks find only a part of all problems. This page is a self-check, not a certificate.

## Checked on every change
`make e2e` opens each page in Japanese and English in Chromium and checks:

| Check | Pages |
|---|---|
| axe 4.14 with the rules for WCAG 2.0, 2.1 and 2.2, levels A and AA: no violation | All 11, in both languages |
| Keyboard alone: ask a question, with a visible focus | Ask |
| The skip link jumps over the menu | Explorer |
| 360 pixels wide, which also covers strong zoom: no sideways scrolling of the page | Dashboard, ask, explorer, review, documents |
| The language of the page and of each language link is announced | All with a language switch |

These checks found real defects during development. The language link on the login page was smaller than 24 pixels, and two buttons for approving a replacement had the same name without saying which decision they belonged to.

## By category of the freee guidelines
| Category | State | How |
|---|---|---|
| マークアップと実装 Markup | Met | Landmarks, headings in order, real tables, lists and buttons. SmartHR UI components for forms |
| ページ全体 Whole page | Met | A title for each page, `lang`, skip link, focus on the heading after a page change |
| ログイン・セッション Login | Partly | No puzzle, and pasting a password is allowed. A session ends after 8 hours without use, **without a warning beforehand** |
| 入力ディバイス Input devices | Met | Everything works with a keyboard. Targets are at least 24 pixels or stand in running text. No gestures |
| テキスト Text | Met | Contrast checked by axe, sizes in `rem`, no text in images |
| 画像化されたテキスト Text as image | Not used | |
| 画像 Images | Met | The only graphic is the decision graph. **The same information is below it as a list** |
| アイコン Icons | Met | 「文書に明記」 and 「AIによる推定」 differ in words, symbol and border, not only in colour |
| リンク Links | Met | Link text says where it leads. New tabs are announced |
| フォーム Forms | Met | Visible labels. Errors are announced and say what to do |
| 動的コンテンツ Dynamic content | Met | Loading, results and errors are announced (`role="status"`, `role="alert"`). `prefers-reduced-motion` is respected |
| 音声・映像コンテンツ Audio and video | Not used | |

"Met" means that the automatic checks pass and that the code was read for this point.

## Reading Japanese
- Line breaks follow Japanese rules (`line-break: strict`), and the line height is 1.7.
- The beginning and end of a quotation are spoken: （引用ここから）, （引用ここまで）.
- Rare characters such as 𠮷 and emoji inside a quotation are shown whole. A browser test covers it.

## Next
1. A test with NVDA and with VoiceOver, in Japanese.
2. A warning before the session ends.
