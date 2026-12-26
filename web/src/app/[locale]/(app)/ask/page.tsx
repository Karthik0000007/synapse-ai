"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";
import { Button, FormControl, Textarea } from "smarthr-ui";
import { api, ApiError, type Evidence, type Reply } from "@/api/client";
import { useSession } from "@/components/session";
import { DecisionStatus, ExternalLink, Failure, Loading, Notice, PageTitle, ProvenanceLabel, QuoteText, useCode, useText } from "@/components/ui";

export default function Ask() {
  const t = useText();
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState("");
  const [reply, setReply] = useState<Reply | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    const text = question.trim();
    if (text.length < 2 || busy) return;
    setBusy(true);
    setError(null);
    setReply(null);
    setAsked(text);
    try {
      setReply(await api<Reply>("/ask", { method: "POST", body: { question: text } }));
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unknown"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageTitle>{t("nav.ask")}</PageTitle>
      <p>{t("ask.intro")}</p>
      <form onSubmit={(e) => void submit(e)} className="stack">
        <FormControl label={t("ask.question")} helpMessage={t("ask.example")}>
          <Textarea value={question} onChange={(e) => setQuestion(e.target.value)} rows={3} maxLength={1000} required width="100%" />
        </FormControl>
        <div><Button type="submit" variant="primary" disabled={busy}>{t("ask.submit")}</Button></div>
      </form>
      {busy && <Loading text={t("ask.working")} />}
      {error && <Failure error={error} retry={() => void submit()} />}
      {reply && <Result reply={reply} question={asked} />}
    </>
  );
}

function Result({ reply, question }: { reply: Reply; question: string }) {
  const t = useText();
  const code = useCode();
  const { locale } = useSession();
  // Number the evidence in the order in which the answer cites it.
  const cited = [...new Set(reply.claims.flatMap((c) => c.evidence_ids))];
  const others = reply.evidence.filter((e) => !cited.includes(e.evidence_id));
  const byId = new Map(reply.evidence.map((e) => [e.evidence_id, e]));
  return (
    <section aria-labelledby="answer">
      <h2 id="answer">{t("ask.answerTo", { question })}</h2>
      {reply.outcome === "abstained" && (
        <Notice kind="warning" title={t("ask.insufficient")}>
          <p>{reply.missing ?? t("ask.insufficientNote")}</p>
        </Notice>
      )}
      {reply.outcome === "search_only" && (
        <Notice kind="info" title={t("ask.searchOnly")}><p>{code("cause", reply.reason ?? "unavailable")}</p></Notice>
      )}
      {reply.replaced_by.length > 0 && (
        <Notice kind="warning" title={t("ask.replaced")}>
          <ul>{reply.replaced_by.map((d) => <li key={d.id}><Link href={`/${locale}/explorer/${d.id}`}>{d.title}</Link></li>)}</ul>
        </Notice>
      )}
      {reply.outcome === "answered" && (
        <>
          <p role="status" className="hidden">{t("ask.ready")}</p>
          <ul className="claims">
            {reply.claims.map((claim, i) => (
              <li key={i} className={claim.kind === "inferred" ? "claim-inferred" : undefined}>
                <ProvenanceLabel value={claim.kind} />
                <p>
                  {claim.text}{" "}
                  {claim.evidence_ids.map((id) => {
                    const n = cited.indexOf(id) + 1;
                    return <a key={id} className="cite" href={`#evidence-${n}`} aria-label={t("ask.evidenceNumber", { n })}>[{n}]</a>;
                  })}
                </p>
              </li>
            ))}
          </ul>
          <p className="note">{t("ask.check")}</p>
          <h3>{t("ask.evidence")}</h3>
          <ol className="evidence-list">
            {cited.map((id, i) => {
              const item = byId.get(id);
              return item && <li key={id} id={`evidence-${i + 1}`} tabIndex={-1}><EvidenceItem item={item} /></li>;
            })}
          </ol>
        </>
      )}
      {others.length > 0 && (
        reply.outcome === "search_only"
          ? <Passages title={t("ask.passages")} items={others} />
          : <details><summary>{t("ask.others", { count: others.length })}</summary><Passages items={others} /></details>
      )}
    </section>
  );
}

function Passages({ title, items }: { title?: string; items: Evidence[] }) {
  return (
    <>
      {title && <h3>{title}</h3>}
      <ul className="evidence-list plain">{items.map((e) => <li key={e.evidence_id}><EvidenceItem item={e} /></li>)}</ul>
    </>
  );
}

function EvidenceItem({ item }: { item: Evidence }) {
  const t = useText();
  const { locale } = useSession();
  return (
    <article>
      {item.decision_id && (
        <p>
          <Link href={`/${locale}/explorer/${item.decision_id}`}>{item.decision_title}</Link>{" "}
          {item.decision_status && <DecisionStatus value={item.decision_status} />}
        </p>
      )}
      {item.provenance === "inferred" && <p><ProvenanceLabel value="inferred" /> {item.text}</p>}
      <QuoteText before={item.before} quote={item.quote} after={item.after} />
      <p className="note">{t("quote.source")} <ExternalLink href={item.source_url}>{item.document_title}</ExternalLink></p>
    </article>
  );
}
