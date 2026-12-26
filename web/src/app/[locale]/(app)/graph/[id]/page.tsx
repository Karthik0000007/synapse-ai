"use client";

import Link from "next/link";
import { use } from "react";
import type { Detail } from "@/api/client";
import { EdgeList } from "@/components/decision";
import { useApi, useSession } from "@/components/session";
import { Failure, Loading, PageTitle, useCode, useText } from "@/components/ui";
import { fitLabel } from "@/text";

const WIDTH = 860;
const ROW = 64;
const BOX = 270;

export default function Graph({ params }: { params: Promise<{ id: string }> }) {
  const id = encodeURIComponent(use(params).id);
  const t = useText();
  const { locale } = useSession();
  const { data, error, reload } = useApi<Detail>(`/decisions/${id}`);
  if (error) return <Failure error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageTitle>{t("graph.title", { title: data.decision.title })}</PageTitle>
      <p><Link href={`/${locale}/explorer/${data.decision.id}`}>{t("graph.back")}</Link></p>
      <Drawing detail={data} />
      <h2>{t("graph.list")}</h2>
      <EdgeList detail={data} />
    </>
  );
}

/** Hidden from screen readers: the list below the drawing says the same. */
function Drawing({ detail }: { detail: Detail }) {
  const code = useCode();
  const edges = detail.edges.filter((e) => e.review_status !== "rejected");
  if (edges.length === 0) return null;
  const height = Math.max(1, edges.length) * ROW + 16;
  const middle = height / 2;
  return (
    <div className="scroll">
      <svg className="graph" viewBox={`0 0 ${WIDTH} ${height}`} width={WIDTH} height={height} aria-hidden="true">
        {edges.map((e, i) => {
          const y = i * ROW + ROW / 2 + 8;
          const type = e.type === "SUPERSEDES" && !e.outgoing ? "SUPERSEDED_BY" : e.type;
          return (
            <g key={e.id}>
              <path d={`M ${BOX} ${middle} C ${BOX + 110} ${middle}, ${WIDTH - BOX - 150} ${y}, ${WIDTH - BOX} ${y}`} className={e.provenance === "inferred" ? "edge edge-inferred" : "edge"} />
              <text x={WIDTH - BOX - 8} y={y - 6} textAnchor="end" className="edge-label">{code("edge", type)}</text>
              <rect x={WIDTH - BOX} y={y - 20} width={BOX - 2} height={40} rx={6} className={e.node_type === "decision" ? "node node-decision" : "node"} />
              <text x={WIDTH - BOX + 12} y={y + 5}>{fitLabel(e.label)}</text>
            </g>
          );
        })}
        <rect x={1} y={middle - 24} width={BOX} height={48} rx={6} className="node node-current" />
        <text x={14} y={middle + 5} className="node-current-text">{fitLabel(detail.decision.title)}</text>
      </svg>
    </div>
  );
}
