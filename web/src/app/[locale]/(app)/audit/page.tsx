"use client";

import { useState } from "react";
import { Button, Table, Td, Th } from "smarthr-ui";
import type { Schemas } from "@/api/client";
import { useApi } from "@/components/session";
import { Failure, Loading, PageTitle, useCode, useDates, useText } from "@/components/ui";

export default function Audit() {
  const t = useText();
  const code = useCode();
  const dates = useDates();
  const [before, setBefore] = useState<number | null>(null);
  const log = useApi<Schemas["AuditPage"]>(`/audit${before ? `?before=${before}` : ""}`);
  const members = useApi<Schemas["MemberInfo"][]>("/members");
  const error = log.error ?? members.error;
  if (error) return <><PageTitle>{t("nav.audit")}</PageTitle><Failure error={error} /></>;
  return (
    <>
      <PageTitle>{t("nav.audit")}</PageTitle>
      <h2>{t("audit.members")}</h2>
      <ul>{members.data?.map((m) => <li key={m.user_id}>{m.email} ({code("role", m.role)})</li>)}</ul>
      <h2>{t("audit.log")}</h2>
      <p>{t("audit.note")}</p>
      {!log.data ? <Loading /> : (
        <>
          <div className="scroll">
            <Table>
              <caption className="hidden">{t("audit.log")}</caption>
              <thead><tr><Th>{t("audit.when")}</Th><Th>{t("audit.who")}</Th><Th>{t("audit.what")}</Th><Th>{t("audit.id")}</Th></tr></thead>
              <tbody>
                {log.data.items.map((a) => (
                  <tr key={a.id}>
                    <Td>{dates.moment(a.occurred_at)}</Td><Td>{a.actor ?? t("audit.system")}</Td>
                    <Td>{code("action", a.action)}</Td><Td><code>{a.resource_id ?? ""}</code></Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
          <div className="row">
            {before !== null && <Button size="S" onClick={() => setBefore(null)}>{t("audit.newest")}</Button>}
            {log.data.next_before && <Button size="S" onClick={() => setBefore(log.data!.next_before)}>{t("audit.older")}</Button>}
          </div>
        </>
      )}
    </>
  );
}
