import { Suspense } from "react";
import type { AppLocale } from "@/i18n";
import { LoginForm } from "./form";

export default async function Login({ params }: PageProps<"/[locale]/login">) {
  const { locale } = await params;
  return <Suspense><LoginForm locale={locale as AppLocale} /></Suspense>;
}
