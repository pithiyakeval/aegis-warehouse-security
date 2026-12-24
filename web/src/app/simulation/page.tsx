import {requireOperator} from "@/server/identity";
import {Suspense} from "react";
import {connection} from "next/server";
import {Workspace} from "@/components/motion";
import {WorkspaceHeader} from "@/components/ui/layout";
import {getMissions} from "@/server/api/aegis";
import {templates} from "./actions";
import Lab from "./lab";
import "./lab.css";

export const metadata={title:"Simulation Lab"};
export default function Page(){
  return <Workspace>
    <WorkspaceHeader eyebrow="Platform · Scenario engineering" title="Simulation Lab"
      description="Rehearse a mission with scripted observations and inspect how AEGIS responds."/>
    <Suspense fallback={<p>Loading the local simulation engine…</p>}><Content/></Suspense>
  </Workspace>
}
async function Content(){
  await connection();
  const user=await requireOperator();
  const [initial,missions]=await Promise.all([templates(),getMissions()]);
  return <Lab key={user.subject} subject={user.subject} initial={initial} stored={missions.ok?missions.data.filter(m=>m.simulated===true)
    .map(m=>({id:m.mission_id,name:m.mission_name})):null}/>
}
