import type { Metadata } from "next";
import "smarthr-ui/smarthr-ui.css";
import "./globals.css";
import { Providers } from "./providers";
import { defaultLocale } from "@/i18n";

export const metadata: Metadata = {
  title: "Synapse AI",
  description: "Engineering decisions with verified citations / 出典付きの設計判断検索",
};

// Locale routing (/ja, /en) arrives with the five screens in Task 18.
export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang={defaultLocale}>
      <body>
        <Providers locale={defaultLocale}>{children}</Providers>
      </body>
    </html>
  );
}
