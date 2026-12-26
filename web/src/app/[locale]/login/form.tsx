"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useState } from "react";
import { Button, FormControl, Input } from "smarthr-ui";
import { api, ApiError, type Session } from "@/api/client";
import { Failure, PageTitle, useText } from "@/components/ui";
import type { AppLocale } from "@/i18n";
import { safeNext } from "@/text";

export function LoginForm({ locale }: { locale: AppLocale }) {
  const t = useText();
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"), locale);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api<Session>("/session", {
        method: "POST",
        body: { email: form.get("email"), password: form.get("password") },
      });
      router.replace(next);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unknown"));
      setBusy(false);
    }
  }

  const other = locale === "ja" ? "en" : "ja";
  return (
    <main className="login">
      <p className="brand">Synapse AI</p>
      <p>{t("app.tagline")}</p>
      <PageTitle>{t("login.title")}</PageTitle>
      {error && <Failure error={error} />}
      <form onSubmit={submit} className="stack">
        <FormControl label={t("login.email")}>
          <Input name="email" type="email" autoComplete="username" required width="100%" />
        </FormControl>
        <FormControl label={t("login.password")}>
          <Input name="password" type="password" autoComplete="current-password" required width="100%" />
        </FormControl>
        <Button type="submit" variant="primary" loading={busy} wide>{t("login.submit")}</Button>
      </form>
      <Link href={`/${other}/login`} hrefLang={other} lang={other}>{t("nav.otherLanguage")}</Link>
    </main>
  );
}
