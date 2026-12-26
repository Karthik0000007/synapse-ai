"use client";

import { useState } from "react";
import type { Schemas } from "@/api/client";
import { DecisionTable } from "@/components/decision";
import { useApi } from "@/components/session";
import { Failure, Loading, PageTitle, Pager, useText } from "@/components/ui";

const LIMIT = 25;

export default function Review() {
  const t = useText();
  const [offset, setOffset] = useState(0);
  const { data, error, reload } = useApi<Schemas["DecisionPage"]>(
    `/decisions?review_status=pending&limit=${LIMIT}&offset=${offset}`,
  );
  return (
    <>
      <PageTitle>{t("nav.review")}</PageTitle>
      <p>{t("review.intro")}</p>
      {error && <Failure error={error} retry={reload} />}
      {!data && !error && <Loading />}
      {data && (
        <>
          <p role="status">{data.total ? t("review.count", { count: data.total }) : t("review.empty")}</p>
          {data.items.length > 0 && <DecisionTable items={data.items} caption={t("nav.review")} base="review" />}
          <Pager total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />
        </>
      )}
    </>
  );
}
