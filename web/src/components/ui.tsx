"use client";

import Link from "next/link";
import { type ReactNode, useEffect, useRef } from "react";
import { useIntl } from "react-intl";
import { Button, Loader, StatusLabel } from "smarthr-ui";
import type { ApiError } from "@/api/client";
import { isMessageKey, type MessageKey } from "@/i18n";

type Values = Record<string, string | number>;

export function useText() {
  const intl = useIntl();
  return (id: MessageKey, values?: Values): string => intl.formatMessage({ id }, values);
}

/** Texts whose key ends in a code from the API. An unknown code is shown as it is. */
export function useCode() {
  const t = useText();
  return (group: string, code: string): string => {
    const key = `${group}.${code}`;
    if (isMessageKey(key)) return t(key);
    const other = `${group}.other`;
    return isMessageKey(other) ? t(other, { code }) : code;
  };
}

export function useDates() {
  const intl = useIntl();
  return {
    /** A moment. Japanese users always see Japan time, wherever the server or browser is. */
    moment: (iso: string) =>
      intl.formatDate(iso, {
        year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit",
        timeZoneName: "short",
      }),
    /** A calendar date without a time. It must not shift with the time zone. */
    day: (date: string) =>
      intl.formatDate(`${date}T00:00:00Z`, {
        year: "numeric", month: "long", day: "numeric", timeZone: "UTC",
      }),
  };
}

export function PageTitle({ children }: { children: string }) {
  const ref = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    document.title = `${children} | Synapse AI`;
  }, [children]);
  useEffect(() => {
    ref.current?.focus(); // so that a screen reader announces the new page
  }, []);
  return <h1 ref={ref} tabIndex={-1} className="page-title">{children}</h1>;
}

export function Loading({ text }: { text?: string }) {
  const t = useText();
  return <p role="status" className="loading"><Loader alt="" size="S" /> {text ?? t("common.loading")}</p>;
}

export function Notice({ kind, title, children }: {
  kind: "info" | "warning" | "error" | "success"; title: string; children?: ReactNode;
}) {
  return (
    <div role={kind === "error" ? "alert" : "status"} className={`notice notice-${kind}`}>
      <p className="notice-title">{title}</p>
      {children}
    </div>
  );
}

export function Failure({ error, retry }: { error: ApiError; retry?: () => void }) {
  const t = useText();
  const code = useCode();
  const known = isMessageKey(`error.${error.code}`);
  return (
    <Notice kind="error" title={known ? code("error", error.code) : t("error.unknown")}>
      {retry && <Button size="S" onClick={retry}>{t("common.retry")}</Button>}
    </Notice>
  );
}

const REVIEW = { pending: "warning", approved: "green", rejected: "grey" } as const;
const STATUS = { proposed: "blue", accepted: "green", superseded: "grey", deprecated: "grey" } as const;

export function ReviewLabel({ value }: { value: string }) {
  const code = useCode();
  return <StatusLabel type={REVIEW[value as keyof typeof REVIEW] ?? "grey"}>{code("reviewStatus", value)}</StatusLabel>;
}

export function DecisionStatus({ value }: { value: string }) {
  const code = useCode();
  return <StatusLabel type={STATUS[value as keyof typeof STATUS] ?? "grey"}>{code("status", value)}</StatusLabel>;
}

/** "Documented" and "inferred by AI" must be impossible to confuse, even without colour. */
export function ProvenanceLabel({ value }: { value: string }) {
  const code = useCode();
  const inferred = value === "inferred";
  return (
    <span className={`provenance ${inferred ? "inferred" : "documented"}`}>
      <span aria-hidden="true">{inferred ? "△ " : "● "}</span>
      {code("provenance", inferred ? "inferred" : "explicit")}
    </span>
  );
}

export function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  const t = useText();
  // Addresses come from our database. Even so, nothing but a web page is ever opened.
  if (!/^https:\/\//i.test(href)) return <span>{children}</span>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}<span className="note">{t("common.newTab")}</span>
    </a>
  );
}

export type Quote = { before: string; quote: string; after: string };

/** The API sends the text in three pieces. The browser counts characters differently from the
    server (𠮷 and emoji are two units here), so it never cuts text by position. */
export function QuoteText({ before, quote, after }: Quote) {
  const t = useText();
  return (
    <blockquote className="quote">
      {before && <span>{before}</span>}
      <mark><span className="hidden">{t("quote.start")}</span>{quote}<span className="hidden">{t("quote.end")}</span></mark>
      {after && <span>{after}</span>}
    </blockquote>
  );
}

export function Pager({ total, limit, offset, onChange }: {
  total: number; limit: number; offset: number; onChange: (offset: number) => void;
}) {
  const t = useText();
  if (total <= limit) return null;
  return (
    <nav className="row" aria-label={t("pager.label")}>
      <Button size="S" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>{t("pager.previous")}</Button>
      <span>{t("pager.position", { from: offset + 1, to: Math.min(total, offset + limit), total })}</span>
      <Button size="S" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>{t("pager.next")}</Button>
    </nav>
  );
}

export { Link };
