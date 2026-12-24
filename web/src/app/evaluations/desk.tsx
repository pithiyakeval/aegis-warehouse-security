"use client";

import { useRef, useState } from "react";
import { Activity, ArrowDownToLine, Plus, Play, Database, X } from "lucide-react";
import { Inspector, type InspectorTab } from "@/components/analyst/inspector";
import { EvidenceDrawer } from "@/components/analyst/answer";
import { evidenceIndex } from "@/lib/analyst";
import { evaluate, registerCase } from "./actions";
import { regression, state, type Case, type Run } from "./rubric";

const pct = (n?: number|null) => n == null ? "—" : Math.round(n*100)+"%";
const time = (r: Run) => new Date(r.started).toLocaleString("en-GB",{timeZone:"UTC",hour12:false})+" UTC";
const latency = (r: Run) => r.elapsed === null ? "—" : (r.elapsed/1000).toFixed(2)+" s";
const metrics = {match:"Answer match", grounding:"Grounded findings", citations:"Valid citations", tools:"Tool overlap"} as const;
const keys = Object.keys(metrics) as (keyof typeof metrics)[];
function report(records: Run[]) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(records,null,2)],{type:"application/json"}));
  const a = document.createElement("a");
  a.href=url; a.download="aegis-evaluations.json"; a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export default function Desk(props: {preferredMission?:string;cases:Case[]; runs:Run[]; enabled:boolean;
  missions:{id:string;name:string;simulated:boolean|null}[]}) {
  const [cases,setCases]=useState(props.cases);
  const [runs,setRuns]=useState(props.runs);
  const [dataset,filter]=useState("");
  const [status,setStatus]=useState("");
  const [selected,select]=useState("");
  const [base,compare]=useState("");
  const [progress,busy]=useState("");
  const [message,warn]=useState("");
  const form=useRef<HTMLDialogElement>(null);
  const stop=useRef(false);
  const datasets=[...new Set(cases.map(c=>c.dataset))];
  const tests=cases.filter(c=>!dataset||dataset===c.dataset);
  const scope=runs.filter(r=>!dataset||r.test.dataset===dataset);
  const done=scope.filter(r=>r.elapsed!==null);
  const passed=done.filter(r=>state(r)==="Passed").length;
  const visible=scope.filter(r=>!status||state(r)===status);
  const current=visible.find(r=>r.id===selected)??visible[0];
  const earlier=current?done.filter(r=>r.version===current.version&&r.test.id===current.test.id&&r.started<current.started):[];
  const previous=earlier.find(r=>r.id===base)??earlier[0];
  const trend=done.slice(0,24).reverse();
  const locked=!!progress||!props.enabled;
  async function execute(queue:Case[]) {
    stop.current=false; warn(""); setStatus(""); compare("");
    try {
      for(const [i,item] of queue.entries()){
        if(stop.current) break;
        busy("Running "+(i+1)+" / "+queue.length+" · "+item.question);
        const run=await evaluate(item.id);
        setRuns(old=>[run,...old]); select(run.id);
        if(run.error){warn("Execution stopped · "+run.error);break;}
      }
    } catch {warn("Could not confirm execution. Refresh to check the local record before retrying.")}
    finally {busy("");}
  }
  return <div className="ev">
    <div className="evbar">
      <select aria-label="Filter dataset" value={dataset} onChange={e=>{filter(e.target.value);compare("");}}>
        <option value="">All datasets ({datasets.length})</option>
        {datasets.map(d=><option key={d}>{d}</option>)}
      </select>
      <button disabled={!visible.length} onClick={()=>report(visible)}><ArrowDownToLine/> Export JSON</button>
      <button disabled={!!progress} onClick={()=>{warn("");form.current?.showModal()}}><Plus/> New case</button>
      <button className="primary" disabled={locked||!tests.length} onClick={()=>execute(tests)}><Play/> Run {tests.length||""} {tests.length===1?"case":"cases"}</button>
    </div>
    {!props.enabled&&<p>Execution requires the server operator key.</p>}
    {progress&&<div className="evbar" role="status"><Activity className="animate-pulse"/>{progress}<button onClick={()=>{stop.current=true;busy("Stopping after this case")}}>Stop after case</button></div>}
    {message&&<p role="alert">{message}</p>}
    <section className="evstats">
      {Object.entries({"Total attempts":scope.length,"Pass rate":done.length?pct(passed/done.length):"—",
        "Failed cases":done.filter(r=>state(r)==="Failed").length,
        "Execution errors":done.filter(r=>r.error).length,
        "Mean latency":done.length?(done.reduce((n,r)=>n+(r.elapsed??0),0)/done.length/1000).toFixed(2)+" s":"—"
      }).map(([k,v])=><div key={k}><small>{k}</small><strong>{v}</strong></div>)}
    </section>
    <div className="evgrid">
      <section><h2><Activity/> Run history <small>Last 24 · oldest first</small></h2>
        <div className="evchart">
          {trend.length?trend.map(r=><button key={r.id} data-state={state(r)}
            title={[time(r),state(r),latency(r)].join(" · ")} aria-label={state(r)+" "+time(r)}
            style={{height:Math.max(6,100*(r.elapsed??0)/Math.max(1,...trend.map(t=>t.elapsed??0)))+"%"}}
            onClick={()=>{setStatus("");select(r.id);compare("")}}/>):<span>No completed attempts</span>}
        </div>
        <footer>Latency · <span data-state="Passed">Passed</span> / <span data-state="Failed">Failed</span> / <span data-state="Error">Error</span></footer>
      </section>
      <section><h2>Quality profile <small>Mean · scored cases</small></h2>
        {keys.map(k=>{
          const values=done.flatMap(r=>r.result?.[k]==null?[]:[r.result[k]]);
          const avg=values.length?values.reduce((a,b)=>a+b)/values.length:null;
          return <div className="evmeter" key={k}>{metrics[k]}<div><i style={{width:avg?pct(avg):"0%"}}/></div>{pct(avg)}<span>n={values.length}</span></div>
        })}
      </section>
    </div>
    <div className="evgrid">
      <section><h2><Database/> Case registry <small>{tests.length} cases</small></h2>
        {!tests.length&&<div className="evempty">Create a case to start a dataset.<p>Choose a mission and define what the answer should contain.</p></div>}
        {tests.map(c=><div className="evrow" key={c.id}><details><summary>{c.question}</summary>
          <p>Expected · {c.expected}</p><p>{c.tools||"Any tool"} / {c.ids||"No required IDs"}</p></details>
          <button disabled={locked} onClick={()=>execute([c])}><Play/> Run</button><small>{c.dataset} · {c.missionId}{props.missions.find(m=>m.id===c.missionId)?.simulated?" · SIMULATED":""}</small></div>)}
      </section>
      <section><h2>Attempts<select aria-label="Filter status" value={status} onChange={e=>setStatus(e.target.value)}>
        <option value="">All states</option>{["Passed","Failed","Error","Unfinished"].map(s=><option key={s}>{s}</option>)}</select></h2>
        {!visible.length&&<div className="evempty">No matching runs</div>}
        {visible.map(r=><button key={r.id} className="evrow" aria-pressed={current===r} onClick={()=>{select(r.id);compare("")}}>
          {r.test.question}<span data-state={state(r)}>{state(r)}</span><small>{time(r)} · {latency(r)}</small></button>)}
      </section>
    </div>
    {current&&<section><h2>Run inspection<button onClick={()=>report([current])}>Export run</button></h2>
      {previous&&<label>Compare with<select value={previous.id} onChange={e=>compare(e.target.value)}>
        {earlier.map(r=><option key={r.id} value={r.id}>{time(r)} · {state(r)}</option>)}</select></label>}
      {previous&&regression(previous,current)&&<p role="alert">Regression · previously passed</p>}
      <div className={previous?"evgrid":""}><Detail key={current.id} run={current} label="Selected"/>
        {previous&&<Detail key={previous.id} run={previous} label="Baseline"/>}</div>
    </section>}
    <details><summary>Scoring methodology · deterministic v2</summary>
      <p>Pass rate includes errors and excludes unfinished attempts. Failed cases count attempts with at least one failed assertion.
      Answer match uses a case-insensitive substring. Grounding checks every finding for supported citations.
      Citations must appear in a finding, the validated ID list and retrieved facts. Removed IDs count against validity. Legacy v1 results retain their original scores.
      Tool overlap is intersection over union of required and successful tools. Failed calls fail the case.
      Brier error compares model confidence with text match, lower is better. No semantic judge. Tokens unavailable.
      Live data may change. Exports contain mission evidence.</p></details>
    <dialog ref={form} aria-label="New case">
      <form onSubmit={async e=>{
        e.preventDefault(); const el=e.currentTarget;
        const input=Object.fromEntries(new FormData(el));
        busy("Saving case");
        try {const c=await registerCase(input);setCases(old=>[c,...old]);filter(c.dataset);el.reset();form.current?.close();}
        catch {warn("Could not save. Check required fields and local storage.")}
        finally{busy("")}
      }}>
        <h2>New test case<button type="button" aria-label="Close" onClick={()=>form.current?.close()}><X/></button></h2>
        <label>Dataset<input name="dataset" list="datasets" defaultValue={dataset} required maxLength={80}/></label>
        <datalist id="datasets">{datasets.map(d=><option key={d}>{d}</option>)}</datalist>
        <label>Mission<select name="missionId" required defaultValue={props.preferredMission??props.missions[0]?.id}><option value="" disabled>Select a stored mission</option>{props.missions.map(m=><option key={m.id} value={m.id}>{m.name} · {m.id}{m.simulated?" · Simulated":""}</option>)}</select></label>
        {!props.missions.length&&<p>No missions available. Check the API and stored missions.</p>}
        <label>Question<textarea name="question" required maxLength={1000}/></label>
        <label>Expected answer fragment<input name="expected" required maxLength={1000}/></label>
        <label>Required evidence IDs · optional<input name="ids" placeholder="Comma-separated" maxLength={2000}/></label>
        <label>Exact tool set · optional<input name="tools" placeholder="Comma-separated tool names" maxLength={500}/></label>
        <p>Cases and evidence are stored locally. Running sends questions to the configured Analyst provider.</p>
        {message&&<p role="alert">{message}</p>}
        <button className="primary" disabled={!props.missions.length||!!progress}>Save case</button>
      </form>
    </dialog>
  </div>
}

function Detail({run:r,label}:{run:Run;label:string}) {
  const [tab,setTab]=useState<InspectorTab>("findings");
  const [id,open]=useState("");
  const a=r.response;
  const facts=evidenceIndex(a?.findings??[],a?.retrieved_evidence??[]);
  return <article><small>{label} · v{r.version} · {time(r)} · {latency(r)}</small>
    <h3 data-state={state(r)}>{state(r)} · {r.test.question}</h3>
    <p>{r.test.dataset} / {r.test.missionId} {a?.simulated?"· Simulated":""}</p>
    <p>Expected · {r.test.expected}</p><p>{r.test.tools||"Any tool"} / {r.test.ids||"No required IDs"}</p>
    {r.error&&<p role="alert">{r.error}</p>}
    {r.result?.reasons.map((reason,i)=><p role="alert" key={i}>{reason}</p>)}
    {a&&<>
      <small>{a.final_answer_provider} · {a.model} · {a.status}</small>
      <p className="whitespace-pre-wrap">{a.answer||"No answer returned"}</p>
      {keys.map(k=><p key={k}>{metrics[k]} · {pct(r.result?.[k])}</p>)}
      <p>Model confidence {pct(a.model_confidence)} · Brier error {r.result?.brier?.toFixed(3)??"—"} · Tokens unavailable</p>
      <Inspector response={a} index={1} missionName={r.test.missionId} requestId={r.requestId}
        known={new Set(a.evidence_ids)} facts={facts} tab={tab} onTab={setTab} onOpenEvidence={open}/>
      <EvidenceDrawer fact={facts.get(id)??null} citedBy={a.findings.filter(f=>f.evidence_ids.includes(id)).map(f=>f.title)} onClose={()=>open("")}/>
    </>}
  </article>
}
