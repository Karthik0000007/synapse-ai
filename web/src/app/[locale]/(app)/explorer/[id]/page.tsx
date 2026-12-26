"use client";

import Link from "next/link";
import { use } from "react";
import type { Detail, Summary } from "@/api/client";
import { DecisionBody, History } from "@/components/decision";
import { useApi, useCan, useSession } from "@/components/session";
import { Failure, Loading, PageTitle, useText } from "@/components/ui";

export default function Decision({ params }: { params: Promise<{ id: string }> }) {
  const id = encodeURIComponent(use(params).id);
  const t = useText();
  const { locale } = useSession();
  const reviewer = useCan("reviewer");
  const { data, error, reload } = useApi<Detail>(`/decisions/${id}`);
  const history = useApi<Summary[]>(`/decisions/${id}/history`);
  if (error) return <Failure error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <article>
      <PageTitle>{data.decision.title}</PageTitle>
      <DecisionBody detail={data} history={history.data && <History items={history.data} current={data.decision.id} />} />
      {reviewer && <p><Link href={`/${locale}/review/${data.decision.id}`}>{t("decision.openReview")}</Link></p>}
    </article>
  );
}
