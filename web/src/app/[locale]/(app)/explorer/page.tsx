"use client";

import { useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useState } from "react";
import { Button, FormControl, Input, Select } from "smarthr-ui";
import type { Schemas } from "@/api/client";
import { DecisionTable } from "@/components/decision";
import { useApi } from "@/components/session";
import { Failure, Loading, PageTitle, Pager, useCode, useText } from "@/components/ui";

const LIMIT = 25;
const STATUSES = ["proposed", "accepted", "superseded", "deprecated"];

export default function Page() {
  return <Suspense><Explorer /></Suspense>;
}

function Explorer() {
  const t = useText();
  const code = useCode();
  const initial = useSearchParams().get("status") ?? "";
  const [filter, setFilter] = useState({ q: "", status: STATUSES.includes(initial) ? initial : "" });
  const [text, setText] = useState("");
  const [offset, setOffset] = useState(0);
  const query = new URLSearchParams({ review_status: "approved", limit: String(LIMIT), offset: String(offset) });
  if (filter.q) query.set("q", filter.q);
  if (filter.status) query.set("status", filter.status);
  const { data, error, loading, reload } = useApi<Schemas["DecisionPage"]>(`/decisions?${query}`);

  function search(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setFilter({ ...filter, q: text.trim() });
  }

  return (
    <>
      <PageTitle>{t("nav.explorer")}</PageTitle>
      <p>{t("explorer.intro")}</p>
      <form className="row end" role="search" onSubmit={search}>
        <FormControl label={t("explorer.search")}><Input value={text} onChange={(e) => setText(e.target.value)} maxLength={200} /></FormControl>
        <FormControl label={t("decision.status")}>
          <Select
            value={filter.status}
            options={[{ label: t("explorer.all"), value: "" }, ...STATUSES.map((s) => ({ label: code("status", s), value: s }))]}
            onChange={(e) => { setOffset(0); setFilter({ ...filter, status: e.target.value }); }}
          />
        </FormControl>
        <Button type="submit">{t("explorer.submit")}</Button>
      </form>
      {error && <Failure error={error} retry={reload} />}
      {loading && !data && <Loading />}
      {data && (
        <>
          <p role="status">{t("explorer.count", { count: data.total })}</p>
          {data.items.length > 0 && <DecisionTable items={data.items} caption={t("nav.explorer")} base="explorer" />}
          <Pager total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />
        </>
      )}
    </>
  );
}
