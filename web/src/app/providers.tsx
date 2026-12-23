"use client";

import { IntlProvider as ReactIntlProvider } from "react-intl";
import { IntlProvider as SmartHRIntlProvider, ThemeProvider, createTheme } from "smarthr-ui";
import type { ReactNode } from "react";
import { type AppLocale, messagesFor } from "@/i18n";

const theme = createTheme();

// SmartHR UI ships its own messages; ours come from src/messages via react-intl.
export function Providers({ locale, children }: { locale: AppLocale; children: ReactNode }) {
  return (
    <ReactIntlProvider locale={locale} defaultLocale="ja" messages={messagesFor(locale)}>
      <SmartHRIntlProvider locale={locale === "ja" ? "ja" : "en-us"}>
        <ThemeProvider theme={theme}>{children}</ThemeProvider>
      </SmartHRIntlProvider>
    </ReactIntlProvider>
  );
}
