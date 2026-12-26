import { SessionGate } from "@/components/session";
import { Shell } from "@/components/shell";
import type { AppLocale } from "@/i18n";

export default async function AppLayout({ children, params }: LayoutProps<"/[locale]">) {
  const { locale } = await params;
  return <SessionGate locale={locale as AppLocale}><Shell>{children}</Shell></SessionGate>;
}
