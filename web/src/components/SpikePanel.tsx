"use client";

import { useState } from "react";
import { FormattedMessage, useIntl } from "react-intl";
import { Button, Table, Td, Th } from "smarthr-ui";
import type { MessageKey } from "@/i18n";

const rows: ReadonlyArray<Record<"decision" | "status" | "rationale", MessageKey>> = [
  { decision: "spike.row1.decision", status: "spike.row1.status", rationale: "spike.row1.rationale" },
  { decision: "spike.row2.decision", status: "spike.row2.status", rationale: "spike.row2.rationale" },
];

export function SpikePanel() {
  const intl = useIntl();
  const [shown, setShown] = useState(false);
  const t = (id: MessageKey) => intl.formatMessage({ id });

  return (
    <section>
      <Button variant="primary" onClick={() => setShown(true)}>
        {t("spike.button")}
      </Button>
      {shown && (
        <p role="status">
          <FormattedMessage id="spike.clicked" values={{ count: 1 }} />
        </p>
      )}
      <Table>
        <caption>{t("spike.table.caption")}</caption>
        <thead>
          <tr>
            <Th>{t("spike.table.decision")}</Th>
            <Th>{t("spike.table.status")}</Th>
            <Th>{t("spike.table.rationale")}</Th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.decision}>
              <Td>{t(r.decision)}</Td>
              <Td>{t(r.status)}</Td>
              <Td>{t(r.rationale)}</Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </section>
  );
}
