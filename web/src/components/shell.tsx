"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import type { ReactNode } from "react";
import { Button, Select } from "smarthr-ui";
import { api, type Session } from "@/api/client";
import type { MessageKey } from "@/i18n";
import { useCan, useSession } from "./session";
import { useText } from "./ui";

const PAGES = [
  ["dashboard", "nav.dashboard"], ["ask", "nav.ask"], ["explorer", "nav.explorer"],
  ["review", "nav.review"], ["documents", "nav.documents"],
] as const satisfies ReadonlyArray<readonly [string, MessageKey]>;

export function Shell({ children }: { children: ReactNode }) {
  const t = useText();
  const { session, locale, setSession } = useSession();
  const admin = useCan("admin");
  const router = useRouter();
  const pathname = usePathname();
  const other = locale === "ja" ? "en" : "ja";
  const pages = admin ? [...PAGES, ["audit", "nav.audit"] as const] : PAGES;

  async function chooseOrganization(id: string) {
    setSession(await api<Session>("/session/organization", { method: "PUT", body: { organization_id: id } }));
    router.push(`/${locale}/dashboard`);
  }

  async function logOut() {
    await api("/session", { method: "DELETE" }).catch(() => undefined);
    router.replace(`/${locale}/login`);
  }

  return (
    <>
      <a className="skip" href="#content">{t("nav.skip")}</a>
      <header className="header">
        <span className="brand">Synapse AI</span>
        <nav aria-label={t("nav.main")}>
          <ul className="menu">
            {pages.map(([path, label]) => {
              const href = `/${locale}/${path}`;
              return (
                <li key={path}>
                  <Link href={href} aria-current={pathname.startsWith(href) ? "page" : undefined}>{t(label)}</Link>
                </li>
              );
            })}
          </ul>
        </nav>
        <div className="row account">
          {session.organizations.length > 1 ? (
            <Select
              aria-label={t("nav.organization")}
              size="S"
              value={session.organization?.id}
              hasBlank={!session.organization}
              options={session.organizations.map((o) => ({ label: o.name, value: o.id }))}
              onChange={(e) => void chooseOrganization(e.target.value)}
            />
          ) : <span>{session.organization?.name}</span>}
          <Link
            href={pathname.replace(/^\/(ja|en)/, `/${other}`)}
            hrefLang={other}
            lang={other}
            onClick={() => void api("/session/locale", { method: "PUT", body: { locale: other } }).catch(() => undefined)}
          >
            {t("nav.otherLanguage")}
          </Link>
          <Button size="S" onClick={() => void logOut()}>{t("nav.logOut")}</Button>
        </div>
      </header>
      <main id="content" className="page" key={session.organization?.id}>
        {session.organization ? children : <p>{t("nav.noOrganization")}</p>}
      </main>
    </>
  );
}
