"use client";

import { useRouter } from "next/navigation";
import { use, useState } from "react";
import { Button, Checkbox } from "smarthr-ui";
import { api, ApiError, type Schemas } from "@/api/client";
import { useApi, useCan, useSession } from "@/components/session";
import { ExternalLink, Failure, Loading, Notice, PageTitle, useCode, useDates, useText } from "@/components/ui";

export default function Document({ params }: { params: Promise<{ id: string }> }) {
  const id = encodeURIComponent(use(params).id);
  const t = useText();
  const code = useCode();
  const dates = useDates();
  const admin = useCan("admin");
  const { data, error, reload } = useApi<Schemas["DocumentText"]>(`/documents/${id}`);
  if (error) return <Failure error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <article>
      <PageTitle>{data.title}</PageTitle>
      <dl className="facts">
        <div><dt>{t("documents.type")}</dt><dd>{code("source", data.source_type)}</dd></div>
        <div><dt>{t("documents.access")}</dt><dd>{data.visibility === "restricted" ? t("documents.restricted") : t("documents.everyone")}</dd></div>
        <div><dt>{t("documents.imported")}</dt><dd>{dates.moment(data.ingested_at)}</dd></div>
        <div><dt>{t("dashboard.repository")}</dt><dd>{data.repository}</dd></div>
        <div><dt>{t("quote.source")}</dt><dd><ExternalLink href={data.url}>{t("quote.original")}</ExternalLink></dd></div>
      </dl>
      {/* Plain text on purpose: an imported document is data, and its markup is never run. */}
      <pre className="document" tabIndex={0} aria-label={t("documents.content")}>{data.content}</pre>
      {admin && <Delete id={data.id} decisions={data.decisions} />}
    </article>
  );
}

function Delete({ id, decisions }: { id: string; decisions: number }) {
  const t = useText();
  const router = useRouter();
  const { locale } = useSession();
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  async function remove() {
    setBusy(true);
    try {
      await api(`/documents/${id}`, { method: "DELETE" });
      router.replace(`/${locale}/documents`);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unknown"));
      setBusy(false);
    }
  }
  return (
    <section>
      <h2>{t("deletion.title")}</h2>
      {error && <Failure error={error} />}
      <Notice kind="warning" title={t("deletion.warning", { count: decisions })}><p>{t("deletion.note")}</p></Notice>
      <Checkbox checked={sure} onChange={(e) => setSure(e.target.checked)}>{t("deletion.confirm")}</Checkbox>
      <div><Button variant="danger" disabled={!sure || busy} onClick={() => void remove()}>{t("deletion.submit")}</Button></div>
    </section>
  );
}
