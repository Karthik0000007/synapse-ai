"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";
import { Button, FormControl, Input, StatusLabel, Table, Td, Th } from "smarthr-ui";
import type { Schemas } from "@/api/client";
import { useApi, useSession } from "@/components/session";
import { Failure, Loading, PageTitle, Pager, useCode, useDates, useText } from "@/components/ui";

const LIMIT = 25;

export default function Documents() {
  const t = useText();
  const code = useCode();
  const dates = useDates();
  const { locale } = useSession();
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error, reload } = useApi<Schemas["DocumentPage"]>(
    `/documents?${new URLSearchParams({ q, limit: String(LIMIT), offset: String(offset) })}`,
  );
  return (
    <>
      <PageTitle>{t("nav.documents")}</PageTitle>
      <p>{t("documents.intro")}</p>
      <form className="row end" role="search" onSubmit={(e: FormEvent) => { e.preventDefault(); setOffset(0); setQ(text.trim()); }}>
        <FormControl label={t("documents.search")}><Input value={text} onChange={(e) => setText(e.target.value)} maxLength={200} /></FormControl>
        <Button type="submit">{t("explorer.submit")}</Button>
      </form>
      {error && <Failure error={error} retry={reload} />}
      {!data && !error && <Loading />}
      {data && (
        <>
          <p role="status">{t("explorer.count", { count: data.total })}</p>
          <div className="scroll">
            <Table>
              <caption className="hidden">{t("nav.documents")}</caption>
              <thead><tr>
                <Th>{t("documents.title")}</Th><Th>{t("documents.type")}</Th><Th>{t("documents.language")}</Th>
                <Th>{t("documents.access")}</Th><Th>{t("documents.decisions")}</Th><Th>{t("documents.imported")}</Th>
              </tr></thead>
              <tbody>
                {data.items.map((d) => (
                  <tr key={d.id}>
                    <Td><Link href={`/${locale}/documents/${d.id}`}>{d.title}</Link></Td>
                    <Td>{code("source", d.source_type)}</Td>
                    <Td>{code("language", d.language)}</Td>
                    <Td>{d.visibility === "restricted" ? <StatusLabel type="red">{t("documents.restricted")}</StatusLabel> : t("documents.everyone")}</Td>
                    <Td>{d.decisions}</Td>
                    <Td>{dates.moment(d.ingested_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
          <Pager total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />
        </>
      )}
    </>
  );
}
