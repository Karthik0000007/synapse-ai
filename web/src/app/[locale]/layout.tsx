import type { Metadata } from "next";
import { headers } from "next/headers";
import { notFound } from "next/navigation";
import "smarthr-ui/smarthr-ui.css";
import "./globals.css";
import { isLocale, messagesFor } from "@/i18n";
import { Providers } from "./providers";

export async function generateMetadata({ params }: LayoutProps<"/[locale]">): Promise<Metadata> {
  const { locale } = await params;
  return isLocale(locale)
    ? { title: "Synapse AI", description: messagesFor(locale)["app.tagline"] }
    : {};
}

export default async function RootLayout({ children, params }: LayoutProps<"/[locale]">) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  await headers(); // rendered per request: the security policy needs a fresh nonce
  return (
    <html lang={locale}>
      <body>
        <Providers locale={locale}>{children}</Providers>
      </body>
    </html>
  );
}
