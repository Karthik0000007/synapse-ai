"use client";

import Link from "next/link";
import { type FormEvent, use, useState } from "react";
import { Button, FormControl, Input, Select, Textarea } from "smarthr-ui";
import { api, ApiError, type Detail, type Schemas } from "@/api/client";
import { DecisionBody } from "@/components/decision";
import { useApi, useCan, useSession } from "@/components/session";
import { Failure, Loading, Notice, PageTitle, useCode, useText } from "@/components/ui";
import type { MessageKey } from "@/i18n";

type Act = (path: string, options: { method: "POST" | "PATCH" | "DELETE"; body?: unknown }, done: MessageKey) => Promise<boolean>;

export default function ReviewDecision({ params }: { params: Promise<{ id: string }> }) {
  const id = encodeURIComponent(use(params).id);
  const t = useText();
  const { locale } = useSession();
  const reviewer = useCan("reviewer");
  const { data, error, reload } = useApi<Detail>(`/decisions/${id}`);
  const [failure, setFailure] = useState<ApiError | null>(null);
  const [done, setDone] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  if (error) return <Failure error={error} retry={reload} />;
  if (!data) return <Loading />;
  const d = data.decision;

  const act: Act = async (path, options, message) => {
    setBusy(true);
    setFailure(null);
    setDone(null);
    try {
      await api(path, options);
      setDone(message);
      return true;
    } catch (e) {
      setFailure(e instanceof ApiError ? e : new ApiError(0, "unknown"));
      return false;
    } finally {
      setBusy(false);
      reload(); // also after a conflict: show what somebody else changed
    }
  };
  const version = { row_version: d.row_version };

  return (
    <article>
      <p><Link href={`/${locale}/review`}>{t("review.back")}</Link></p>
      <PageTitle>{d.title}</PageTitle>
      {failure && <Failure error={failure} />}
      {done && <Notice kind="success" title={t(done)} />}
      {reviewer ? (
        <div className="row actions">
          {d.review_status !== "approved" && (
            <Button variant="primary" disabled={busy} onClick={() => void act(`/decisions/${d.id}/approve`, { method: "POST", body: version }, "review.approved")}>{t("review.approve")}</Button>
          )}
          {d.review_status !== "rejected" && (
            <Button variant="danger" disabled={busy} onClick={() => void act(`/decisions/${d.id}/reject`, { method: "POST", body: version }, "review.rejected")}>{t("review.reject")}</Button>
          )}
        </div>
      ) : <Notice kind="info" title={t("review.readOnly")} />}
      <DecisionBody detail={data} />
      {reviewer && (
        <>
          <Supersessions detail={data} act={act} busy={busy} />
          <Edit key={d.row_version} detail={data} act={act} busy={busy} />
        </>
      )}
    </article>
  );
}

function Supersessions({ detail, act, busy }: { detail: Detail; act: Act; busy: boolean }) {
  const t = useText();
  const d = detail.decision;
  const proposed = detail.edges.filter((e) => e.type === "SUPERSEDES" && e.review_status === "pending");
  const candidates = useApi<Schemas["DecisionPage"]>(d.review_status === "approved" ? "/decisions?review_status=approved&limit=100" : null);
  const [old, setOld] = useState("");
  const others = candidates.data?.items.filter((x) => x.id !== d.id && x.status !== "superseded") ?? [];
  const chosen = others.find((x) => x.id === old);
  return (
    <section>
      <h2>{t("supersession.title")}</h2>
      <p>{t("supersession.note")}</p>
      <ul className="edges">
        {proposed.map((e) => {
          const [newer, older, version] = e.outgoing
            ? [d.id, e.node_id, e.row_version] : [e.node_id, d.id, d.row_version];
          return (
            <li key={e.id}>
              <p id={`proposed-${e.id}`}>{e.outgoing ? t("supersession.replaces", { title: e.label }) : t("supersession.replacedBy", { title: e.label })}</p>
              <div className="row">
                <Button size="S" aria-describedby={`proposed-${e.id}`} disabled={busy} onClick={() => void act(`/decisions/${newer}/supersessions`, { method: "POST", body: { replaces: older, row_version: version } }, "supersession.done")}>{t("supersession.approve")}</Button>
                <Button size="S" aria-describedby={`proposed-${e.id}`} disabled={busy} onClick={() => void act(`/decisions/${newer}/supersessions/${older}`, { method: "DELETE" }, "supersession.dismissed")}>{t("supersession.reject")}</Button>
              </div>
            </li>
          );
        })}
      </ul>
      {others.length > 0 && (
        <form className="row end" onSubmit={(e: FormEvent) => {
          e.preventDefault();
          if (chosen) void act(`/decisions/${d.id}/supersessions`, { method: "POST", body: { replaces: chosen.id, row_version: chosen.row_version } }, "supersession.done");
        }}>
          <FormControl label={t("supersession.choose")}>
            <Select value={old} hasBlank options={others.map((x) => ({ label: x.title, value: x.id }))} onChange={(e) => setOld(e.target.value)} />
          </FormControl>
          <Button type="submit" disabled={busy || !chosen}>{t("supersession.record")}</Button>
        </form>
      )}
    </section>
  );
}

function Edit({ detail, act, busy }: { detail: Detail; act: Act; busy: boolean }) {
  const t = useText();
  const code = useCode();
  const d = detail.decision;
  const documents = [...new Map(detail.evidence.map((p) => [p.document_id, p.document_title]))]
    .map(([value, label]) => ({ value, label }));
  const [title, setTitle] = useState(d.title);
  const [option, setOption] = useState(d.chosen_option ?? "");
  const [statement, setStatement] = useState("");
  const current = detail.statements.find((s) => s.id === statement);

  function saveStatement(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const passage = String(form.get("passage") ?? "").trim();
    void act(`/decisions/${d.id}`, {
      method: "PATCH",
      body: {
        row_version: d.row_version,
        statements: [{
          id: current?.id ?? null, kind: form.get("kind"), body: form.get("body"), provenance: form.get("provenance"),
          passage: passage ? { document_id: form.get("document"), text: passage } : null,
        }],
      },
    }, "review.saved");
  }

  return (
    <details>
      <summary>{t("edit.title")}</summary>
      <form className="stack" onSubmit={(e) => {
        e.preventDefault();
        void act(`/decisions/${d.id}`, { method: "PATCH", body: { row_version: d.row_version, title, chosen_option: option } }, "review.saved");
      }}>
        <FormControl label={t("decision.title")}><Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={500} required width="100%" /></FormControl>
        <FormControl label={t("decision.chosen")}><Input value={option} onChange={(e) => setOption(e.target.value)} maxLength={500} width="100%" /></FormControl>
        <div><Button type="submit" disabled={busy}>{t("common.save")}</Button></div>
      </form>
      <h3>{t("edit.statement")}</h3>
      <FormControl label={t("edit.which")}>
        <Select value={statement} onChange={(e) => setStatement(e.target.value)} options={[
          { label: t("edit.new"), value: "" },
          ...detail.statements.map((s) => ({ label: `${code("kind", s.kind)}: ${s.body.slice(0, 40)}`, value: s.id })),
        ]} />
      </FormControl>
      <form key={statement} className="stack" onSubmit={saveStatement}>
        <FormControl label={t("edit.kind")}>
          <Select name="kind" defaultValue={current?.kind ?? "rationale"} options={["context", "problem", "rationale", "alternative", "constraint", "consequence"].map((k) => ({ label: code("kind", k), value: k }))} />
        </FormControl>
        <FormControl label={t("edit.body")}><Textarea name="body" defaultValue={current?.body} required maxLength={5000} width="100%" /></FormControl>
        <FormControl label={t("edit.provenance")} helpMessage={t("edit.provenanceHelp")}>
          <Select name="provenance" defaultValue={current?.provenance ?? "explicit"} options={["explicit", "inferred"].map((p) => ({ label: code("provenance", p), value: p }))} />
        </FormControl>
        <FormControl label={t("edit.document")}><Select name="document" options={documents} /></FormControl>
        <FormControl label={t("edit.passage")} helpMessage={t("edit.passageHelp")}><Textarea name="passage" maxLength={5000} width="100%" /></FormControl>
        <div className="row">
          <Button type="submit" disabled={busy}>{t("common.save")}</Button>
          {current && (
            <Button variant="danger" disabled={busy} onClick={() => void act(`/decisions/${d.id}`, {
              method: "PATCH",
              body: { row_version: d.row_version, statements: [{ id: current.id, kind: current.kind, provenance: current.provenance, delete: true }] },
            }, "review.saved")}>{t("edit.delete")}</Button>
          )}
        </div>
      </form>
    </details>
  );
}
