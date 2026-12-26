"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { Table, Td, Th } from "smarthr-ui";
import type { Detail, Passage, Summary } from "@/api/client";
import { useSession } from "./session";
import { DecisionStatus, ExternalLink, ProvenanceLabel, QuoteText, ReviewLabel, useCode, useDates, useText } from "./ui";

export function DecisionTable({ items, caption, base }: { items: Summary[]; caption: string; base: "explorer" | "review" }) {
  const t = useText();
  const code = useCode();
  const dates = useDates();
  const { locale } = useSession();
  return (
    <div className="scroll">
      <Table>
        <caption className="hidden">{caption}</caption>
        <thead><tr>
          <Th>{t("decision.title")}</Th><Th>{t("decision.status")}</Th><Th>{t("decision.review")}</Th>
          <Th>{t("decision.rationale")}</Th><Th>{t("decision.date")}</Th><Th>{t("decision.confidence")}</Th>
        </tr></thead>
        <tbody>
          {items.map((d) => (
            <tr key={d.id}>
              <Td><Link href={`/${locale}/${base}/${d.id}`}>{d.title}</Link></Td>
              <Td><DecisionStatus value={d.status} /></Td>
              <Td><ReviewLabel value={d.review_status} /></Td>
              <Td>{code("rationale", d.rationale_status)}</Td>
              <Td>{d.decision_date ? dates.day(d.decision_date) : t("decision.noDate")}</Td>
              <Td>{Math.round(d.confidence * 100)}%</Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
}

export function Passages({ items }: { items: Passage[] }) {
  const t = useText();
  const { locale } = useSession();
  return items.map((p) => (
    <figure key={p.evidence_id} className="passage">
      {p.purpose === "reference" && <p className="note">{t("quote.reference")}</p>}
      <QuoteText before={p.before} quote={p.quote} after={p.after} />
      <figcaption className="note">
        {t("quote.source")} <Link href={`/${locale}/documents/${p.document_id}`}>{p.document_title}</Link>{" / "}
        <ExternalLink href={p.source_url}>{t("quote.original")}</ExternalLink>
      </figcaption>
    </figure>
  ));
}

export function DecisionBody({ detail, history }: { detail: Detail; history?: ReactNode }) {
  const t = useText();
  const code = useCode();
  const dates = useDates();
  const { locale } = useSession();
  const d = detail.decision;
  const linked = detail.edges.filter((e) => e.review_status !== "rejected");
  return (
    <>
      <p className="row"><DecisionStatus value={d.status} /><ReviewLabel value={d.review_status} /></p>
      <dl className="facts">
        <div><dt>{t("decision.chosen")}</dt><dd>{d.chosen_option ?? t("decision.notStated")}</dd></div>
        <div><dt>{t("decision.date")}</dt><dd>{d.decision_date ? dates.day(d.decision_date) : t("decision.noDate")}</dd></div>
        <div><dt>{t("decision.rationale")}</dt><dd>{code("rationale", d.rationale_status)}</dd></div>
        <div><dt>{t("decision.confidence")}</dt><dd>{Math.round(d.confidence * 100)}% <span className="note">{t("decision.confidenceNote")}</span></dd></div>
      </dl>
      {history}
      <section>
        <h2>{t("decision.evidence")}</h2>
        <Passages items={detail.evidence} />
      </section>
      <section>
        <h2>{t("decision.statements")}</h2>
        {d.rationale_status === "unavailable" && <p className="notice notice-warning">{t("decision.noRationale")}</p>}
        {detail.statements.length === 0 && d.rationale_status !== "unavailable" && <p>{t("common.none")}</p>}
        <ul className="statements">
          {detail.statements.map((s) => (
            <li key={s.id} className={s.provenance === "inferred" ? "claim-inferred" : undefined}>
              <p className="row"><strong>{code("kind", s.kind)}</strong><ProvenanceLabel value={s.provenance} /></p>
              <p>{s.body}</p>
              <Passages items={s.evidence} />
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>{t("decision.links")}</h2>
        {linked.length === 0 ? <p>{t("common.none")}</p> : (
          <>
            <EdgeList detail={detail} />
            <p><Link href={`/${locale}/graph/${d.id}`}>{t("decision.openGraph")}</Link></p>
          </>
        )}
      </section>
    </>
  );
}

export function EdgeList({ detail }: { detail: Detail }) {
  const t = useText();
  const code = useCode();
  const { locale } = useSession();
  return (
    <ul className="edges">
      {detail.edges.filter((e) => e.review_status !== "rejected").map((e) => (
        <li key={e.id}>
          <span>{code("edge", e.type === "SUPERSEDES" && !e.outgoing ? "SUPERSEDED_BY" : e.type)}:</span>{" "}
          {e.node_type === "decision"
            ? <Link href={`/${locale}/explorer/${e.node_id}`}>{e.label}</Link>
            : <><span>{e.label}</span> <span className="note">({code("node", e.node_type)})</span></>}{" "}
          <ProvenanceLabel value={e.provenance} />
          {e.review_status === "pending" && <span className="note"> {t("review.pendingLink")}</span>}
        </li>
      ))}
    </ul>
  );
}

export function History({ items, current }: { items: Summary[]; current: string }) {
  const t = useText();
  const dates = useDates();
  const { locale } = useSession();
  if (items.length < 2) return null;
  return (
    <section>
      <h2>{t("decision.history")}</h2>
      <ol className="history">
        {items.map((d) => (
          <li key={d.id} aria-current={d.id === current ? "true" : undefined}>
            {d.id === current ? <strong>{d.title}</strong> : <Link href={`/${locale}/explorer/${d.id}`}>{d.title}</Link>}{" "}
            <DecisionStatus value={d.status} />
            {d.decision_date && <span className="note"> {dates.day(d.decision_date)}</span>}
          </li>
        ))}
      </ol>
    </section>
  );
}
