import { requireOperator } from "@/server/identity";
import { Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { getMissions } from "@/server/api/aegis";
import { operatorKeyConfigured } from "@/server/api/client";
import { claimSummary, registry } from "./store";
import Desk from "./desk";
import "./evaluation.css";

export const metadata = { title: "Agent Evaluations" };
import { Suspense } from "react";
import { connection } from "next/server";
export default function Page({searchParams}:PageProps<"/evaluations">){return <Suspense fallback={<p>Loading evaluations…</p>}><Content params={searchParams}/></Suspense>}

async function Content({params}:{params:PageProps<"/evaluations">["searchParams"]}) {
  const {mission}=await params;
  await connection();
  const user = await requireOperator();
  const [data, missions, claims] = await Promise.all([registry(), getMissions(), claimSummary()]);
  return <Workspace>
    <WorkspaceHeader eyebrow="Intelligence · AI Analyst" title="Agent evaluations"
      description="Test answers against stored mission evidence and compare repeated investigations." />
    {claims === "invalid" ? <p role="alert">Claim benchmark unavailable. Quality gate blocked.</p> : claims && (
      <section aria-label="Blind claim benchmark" className="space-y-2 rounded-xl border p-4">
        <h2 className="font-medium">Independent claim review &middot; {claims.benchmark}</h2>
        <p>{claims.reviewers} reviewers &middot; {claims.paired} of 24 claims reviewed twice</p>
        <p>Release gate &middot; {claims.gate.replaceAll("_", " ").toLowerCase()}</p>
        {claims.metrics ? Object.entries(claims.metrics).map(([name, row]) => (
          <p key={name}>{name} &middot; False acceptance {fraction(row.false_accept)}
            {" "}&middot; False rejection {fraction(row.false_reject)}</p>
        )) : <p>Human reference labels incomplete. Accuracy unavailable.</p>}
        <p className="text-sm">{claims.prompt} &middot; {claims.verifier.slice(0, 18)}</p>
      </section>
    )}
    <Desk preferredMission={typeof mission==="string"?mission:undefined} {...data} enabled={operatorKeyConfigured()} missions={missions.ok ?
      missions.data.filter(m => user.operate.has(m.mission_id)).map(m => ({id:m.mission_id, name:m.mission_name, simulated:m.simulated})) : []}/>
  </Workspace>;
}

function fraction({ count, total }: { count: number; total: number }) {
  return total ? [count, total].join("/") : "unavailable";
}
