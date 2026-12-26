"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Table, Td, Th } from "smarthr-ui";
import { api, ApiError, type Schemas } from "@/api/client";
import { useApi, useCan, useSession } from "@/components/session";
import { Failure, Loading, PageTitle, useCode, useDates, useText } from "@/components/ui";

const sum = (counts: Record<string, number>) => Object.values(counts).reduce((a, b) => a + b, 0);

export default function Dashboard() {
  const t = useText();
  const { locale } = useSession();
  const { data, error, reload } = useApi<Schemas["Dashboard"]>("/dashboard");
  if (error) return <Failure error={error} retry={reload} />;
  if (!data) return <Loading />;
  const approved = sum(data.decisions_by_status);
  const tiles = [
    { label: t("dashboard.pending"), value: data.decisions_by_review.pending ?? 0, href: "review" },
    { label: t("dashboard.approved"), value: approved, href: "explorer" },
    { label: t("dashboard.superseded"), value: data.decisions_by_status.superseded ?? 0, href: "explorer?status=superseded" },
    { label: t("dashboard.documents"), value: data.documents, href: "documents" },
  ];
  return (
    <>
      <PageTitle>{t("nav.dashboard")}</PageTitle>
      <p className="note">{t("dashboard.scope")}</p>
      <ul className="tiles">
        {tiles.map((x) => (
          <li key={x.label}>
            <Link href={`/${locale}/${x.href}`}><span className="tile-value">{x.value}</span>{x.label}</Link>
          </li>
        ))}
      </ul>
      <Rationale counts={data.approved_by_rationale} total={approved} />
      <Repositories />
      <Jobs />
      <Failures />
    </>
  );
}

function Rationale({ counts, total }: { counts: Record<string, number>; total: number }) {
  const t = useText();
  const code = useCode();
  return (
    <section>
      <h2>{t("dashboard.rationale")}</h2>
      <p className="note">{t("dashboard.rationaleNote")}</p>
      <dl className="bars">
        {(["explicit", "inferred", "unavailable"] as const).map((key) => {
          const count = counts[key] ?? 0;
          return (
            <div key={key}>
              <dt>{code("rationale", key)}</dt>
              <dd><span className={`bar bar-${key}`} style={{ width: `${total ? (count / total) * 100 : 0}%` }} aria-hidden="true" /> {t("dashboard.of", { count, total })}</dd>
            </div>
          );
        })}
      </dl>
    </section>
  );
}

function Repositories() {
  const t = useText();
  const dates = useDates();
  const admin = useCan("admin");
  const { data, error } = useApi<Schemas["Repository"][]>("/repositories");
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState<ApiError | null>(null);
  async function start(id: string) {
    setFailure(null);
    try {
      await api(`/repositories/${id}/imports`, { method: "POST" });
      setMessage(t("dashboard.importStarted"));
    } catch (e) {
      if (e instanceof ApiError) setFailure(e);
    }
  }
  return (
    <section>
      <h2>{t("dashboard.repositories")}</h2>
      {(error ?? failure) && <Failure error={(error ?? failure)!} />}
      <p role="status">{message}</p>
      {data && (
        <div className="scroll">
          <Table>
            <thead><tr>
              <Th>{t("dashboard.repository")}</Th><Th>{t("dashboard.purpose")}</Th><Th>{t("dashboard.documents")}</Th>
              <Th>{t("dashboard.lastImport")}</Th>{admin && <Th>{t("common.actions")}</Th>}
            </tr></thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.id}>
                  <Td>{r.external_id}</Td><Td>{r.processing_purpose}</Td><Td>{r.documents}</Td>
                  <Td>{r.last_import ? dates.moment(r.last_import) : t("common.none")}</Td>
                  {admin && <Td><Button size="S" onClick={() => void start(r.id)}>{t("dashboard.import")}<span className="hidden">: {r.external_id}</span></Button></Td>}
                </tr>
              ))}
            </tbody>
          </Table>
        </div>
      )}
    </section>
  );
}

function Jobs() {
  const t = useText();
  const code = useCode();
  const dates = useDates();
  const { data, error } = useApi<Schemas["Job"][]>("/jobs");
  return (
    <section>
      <h2>{t("dashboard.jobs")}</h2>
      {error && <Failure error={error} />}
      {data?.length === 0 && <p>{t("common.none")}</p>}
      {data && data.length > 0 && (
        <div className="scroll">
          <Table>
            <thead><tr>
              <Th>{t("dashboard.repository")}</Th><Th>{t("job.state")}</Th><Th>{t("job.created")}</Th>
              <Th>{t("job.updated")}</Th><Th>{t("job.unchanged")}</Th><Th>{t("job.failed")}</Th><Th>{t("job.at")}</Th>
            </tr></thead>
            <tbody>
              {data.slice(0, 5).map((j) => (
                <tr key={j.id}>
                  <Td>{j.repository}</Td><Td>{code("jobState", j.state)}</Td><Td>{j.documents_created}</Td>
                  <Td>{j.documents_updated}</Td><Td>{j.documents_unchanged}</Td><Td>{j.documents_failed}</Td>
                  <Td>{dates.moment(j.finished_at ?? j.created_at)}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </div>
      )}
    </section>
  );
}

function Failures() {
  const t = useText();
  const code = useCode();
  const admin = useCan("admin");
  const { data, error, reload } = useApi<Schemas["Failures"]>(admin ? "/failures" : null);
  const [failure, setFailure] = useState<ApiError | null>(null);
  if (!admin) return null;
  async function retry(path: string) {
    setFailure(null);
    try {
      await api(path, { method: "POST" });
      reload();
    } catch (e) {
      if (e instanceof ApiError) setFailure(e);
    }
  }
  const rows = [
    ...(data?.jobs ?? []).map((j) => ({ key: j.id, what: t("failures.import"), name: j.repository, error: j.error_code, path: `/jobs/${j.id}/retry` })),
    ...(data?.extractions ?? []).map((x) => ({ key: x.document_id, what: t("failures.extraction"), name: x.title, error: x.error_code, path: `/documents/${x.document_id}/extraction` })),
  ];
  return (
    <section>
      <h2>{t("failures.title")}</h2>
      {(error ?? failure) && <Failure error={(error ?? failure)!} />}
      {data && rows.length === 0 && <p>{t("failures.none")}</p>}
      {rows.length > 0 && (
        <div className="scroll">
          <Table>
            <thead><tr><Th>{t("failures.kind")}</Th><Th>{t("failures.name")}</Th><Th>{t("failures.cause")}</Th><Th>{t("common.actions")}</Th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key}>
                  <Td>{r.what}</Td><Td>{r.name}</Td><Td>{r.error ? code("cause", r.error) : ""}</Td>
                  <Td><Button size="S" onClick={() => void retry(r.path)}>{t("common.retry")}<span className="hidden">: {r.name}</span></Button></Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </div>
      )}
    </section>
  );
}
