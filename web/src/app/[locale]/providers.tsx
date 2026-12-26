"use client";

import type { ReactNode } from "react";
import { IntlProvider as ReactIntlProvider } from "react-intl";
import { createTheme, IntlProvider as SmartHRIntlProvider, ThemeProvider } from "smarthr-ui";
import { type AppLocale, messagesFor } from "@/i18n";

const theme = createTheme();

// SmartHR UI ships its own messages; ours come from src/messages via react-intl.
export function Providers({ locale, children }: { locale: AppLocale; children: ReactNode }) {
  return (
    <ReactIntlProvider
      locale={locale === "ja" ? "ja-JP" : "en"}
      defaultLocale="ja-JP"
      timeZone={locale === "ja" ? "Asia/Tokyo" : undefined}
      messages={messagesFor(locale)}
    >
      <SmartHRIntlProvider locale={locale === "ja" ? "ja" : "en-us"}>
        <ThemeProvider theme={theme}>{children}</ThemeProvider>
      </SmartHRIntlProvider>
    </ReactIntlProvider>
  );
}
