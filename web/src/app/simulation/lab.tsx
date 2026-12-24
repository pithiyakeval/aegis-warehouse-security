"use client";

import {useCallback,useEffect,useRef,useState} from "react";
import {Play,Pause,RotateCcw,Repeat,Plus,X,Activity,Layers,ChevronRight} from "lucide-react";
import {SavePanel} from "./save-panel";
import {simulate} from "./actions";
import {scenario,summary,nextTime,type Scenario,type Run,type Snapshot,type Step} from "./model";

type Props={subject:string;initial:Scenario|null;stored:{id:string;name:string}[]|null};
type State="Ready"|"Analyzing"|"Playing"|"Paused"|"Complete"|"Failed";
const stamp=(time:string)=>time.slice(5,16).replace("T"," · ");

export default function Lab({subject,initial,stored}:Props){
  const key="aegis.lab.v2."+subject;
  const [cases,setCases]=useState<Scenario[]>(initial?[initial]:[]);
  const [selected,choose]=useState(0);
  const [history,save]=useState<Snapshot[]>([]);
  const [run,load]=useState<Run>();
  const [state,change]=useState<State>("Ready");
  const [count,seek]=useState(0);
  const [speed,rate]=useState(1);
  const [message,warn]=useState("");
  const [draft,edit]=useState<Scenario>();
  const [problem,invalid]=useState("");
  const [detail,inspect]=useState<{title:string;value:unknown}>();
  const [left,pickLeft]=useState(0);
  const [right,pickRight]=useState(1);
  const editor=useRef<HTMLDialogElement>(null);
  const drawer=useRef<HTMLDialogElement>(null);
  const recording=useRef(false);
  useEffect(()=>{
    const id=setTimeout(()=>{
      try{
        const raw=sessionStorage.getItem(key);
        if(raw){
          const data=JSON.parse(raw);
          setCases(data.cases);save(data.history);
        }
      }catch{warn("Could not read this tab’s session.")}
    },0);
    return ()=>clearTimeout(id);
  },[key]);
  const persist=useCallback((items:Scenario[],runs:Snapshot[])=>{
    try{sessionStorage.setItem(key,JSON.stringify({cases:items,history:runs}))}
    catch{warn("Session storage unavailable or full. New changes are in memory only.")}
  },[key]);
  useEffect(()=>{
    if(state!=="Playing"||!run)return;
    const timer=setTimeout(()=>{
      seek(count+1);
      if(count+1===run.steps.length){
        change("Complete");
        if(recording.current){
          recording.current=false;
          const runs=[{...run,completed:new Date().toISOString()},...history].slice(0,12);
          save(runs);persist(cases,runs);pickLeft(0);pickRight(1);
        }
      }
    },1150/speed);
    return ()=>clearTimeout(timer);
  },[state,run,count,speed,cases,history,persist]);

  const config=run?.config??cases[selected];
  const active=state==="Analyzing";
  const locked=active||state==="Playing";
  const total=config?.events.length??0;
  const progress=total?Math.round(100*count/total):0;
  const stats=run?summary(run,count):null;
  const current=config?.events[count-1];

  function reset(index=selected){
    recording.current=false;choose(index);load(undefined);seek(0);change("Ready");warn("");
  }
  async function start(){
    if(!config)return;
    change("Analyzing");seek(0);load(undefined);warn("");
    try{
      const result=await simulate(config);
      if(!result.run){warn(result.error);change("Failed");return}
      recording.current=true;load(result.run);change("Playing");
    }catch{warn("Connection interrupted. Retry the local simulation.");change("Failed")}
  }
  function show(title:string,value:unknown){
    inspect({title,value});drawer.current?.showModal();
  }
  function update(index:number,fields:Partial<Scenario["events"][number]>){
    if(draft)edit({...draft,events:draft.events.map((e,i)=>i===index?{...e,...fields}:e)});
  }
  const [mission,setMission]=useState("");
  const storedId=mission||stored?.[0]?.id;
  return <div className="lab">
    <div className="lbar"><b>SIMULATED</b> Session playback · No device connections
      <button disabled={!config||locked} onClick={()=>{
        if(config){edit({...config,name:config.name.slice(0,70)+" · Copy"});invalid("");editor.current?.showModal()}
      }}><Plus/>New scenario</button>
    </div>
    {!initial&&<p role="alert">The scripted template could not load. Check the local Python engine and reload.</p>}
    {message&&<p role="alert">{message}</p>}
    <div className="lgrid">
      <section><h2><Layers/>Scenarios <small>{cases.length}</small></h2>
        {cases.map((c,i)=><button className="lcase" key={i} disabled={locked} aria-pressed={i===selected}
          onClick={()=>reset(i)}><span>{c.name}</span><ChevronRight/><small>{c.drone} · {c.events.length} observations</small></button>)}
        {config&&<div className="lmeta"><small>SCENARIO DETAILS</small>
          <p>{config.drone} · Text input</p>
          <p>{new Set(config.events.map(e=>e.location)).size} locations</p>
          <p>{stamp(config.events[0]!.time)} → {stamp(config.events.at(-1)!.time)}</p>
          <button onClick={()=>show("Scenario definition",config)}>Inspect inputs</button>
        </div>}
      </section>
      <section>
        <h2><Activity/>Mission timeline <small role="status">{state} · {progress}%</small></h2>
        <div className="lbody">
          <div className="lmetrics">{Object.entries({"Observations":count+" / "+total,"Rule hits":stats?.hits.length??"—","Incidents":stats?.incidents.length??"—","Battery":current?current.battery+"%":"—"}).map(([label,value])=><div key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>
          <div className="lplot">
            <svg viewBox="0 0 600 106" preserveAspectRatio="none" aria-label="Scripted battery by observation" role="img">
              {[5,30,55,80,105].map(y=><path key={y} d={"M0 "+y+"H600"} stroke="#33312f"/>)}
              {[total,count].map((n,j)=><polyline key={j} fill="none" stroke={j?"#b39bee":"#66605b"} strokeWidth="2" points={config?.events.slice(0,n).map((e,i)=>[(i+.5)*600/total,105-e.battery].join(",")).join(" ")}/>)}
            </svg>
            <div>{config?.events.map((e,i)=><button key={i} aria-label={"Inspect observation "+(i+1)} title={e.time+" · "+e.location} data-seen={i<count}
              onClick={()=>show("Observation "+(i+1),{input:e,result:i<count?run?.steps[i]:undefined})}>
              <i style={{bottom:(e.battery*.94)+"%"}}/>{i<count&&!!run?.steps[i]?.hits.length&&<em/>}</button>)}</div>
          </div>
          <div className="lscale"><span>Battery · %</span><span>◆ Rule hit</span><span>Site time · event steps</span></div>
          <progress value={active?undefined:count} max={total||1}/>
          <div className="lcontrols">
            {state==="Playing"?<button className="main" onClick={()=>change("Paused")}><Pause/>Pause</button>:
            state==="Paused"?<button className="main" onClick={()=>change("Playing")}><Play/>Resume</button>:
            <button className="main" disabled={active||!config} onClick={start}><Play/>{active?"Analyzing…":state==="Complete"?"Run again":"Start"}</button>}
            <button disabled={!run||locked} onClick={()=>{recording.current=false;seek(0);change("Playing")}}><Repeat/>Replay</button>
            <button disabled={active} onClick={()=>reset()}><RotateCcw/>Reset</button>
            <select aria-label="Playback speed" value={speed} onChange={e=>rate(+e.target.value)}>{[.5,1,2,4,8].map(n=><option key={n} value={n}>{n}×</option>)}</select>
          </div>
          <p>{current?stamp(current.time)+" · "+current.location+" · "+current.text:active?"Analyzing mission prefixes in memory…":"Start to analyze the script, then play one observation at a time."}</p>
          {run&&<button onClick={()=>show("Run provenance",{mission:run.mission,sha256:run.digest,version:run.version,engine:run.config_hash,evidence:run.evidence_hash,config:run.config})}>SIMULATED · {run.digest.slice(0,12)} · v{run.version}</button>}
          {run&&state==="Complete"&&<SavePanel key={run.digest} run={run} onStored={setMission}/>}
        </div>
      </section>
    </div>
    <div className="lpair">
      <section><h2>Observation log <small>SIMULATED</small></h2>
        <div className="llist">{config?.events.map((e,i)=><button key={i} className="lrow" data-current={i===count-1} onClick={()=>show("Frame and telemetry",{input:e,records:i<count?run?.steps[i]:undefined})}>
          <small>{stamp(e.time)} · {e.location} · {i<count?"Processed":"Script"}</small>{e.text}
          <small>{e.altitude} m · {e.battery}% battery</small></button>)}</div>
      </section>
      <section><h2>Incidents & evidence <small>SIMULATED</small></h2>
        <div className="llist">
          {!stats?.incidents.length&&<p>{count?"No incidents through this step.":"Run the scenario to inspect rule hits and linked evidence."}</p>}
          {stats?.incidents.map(i=><button className="lrow" key={i.incident_id} onClick={()=>show(i.title,{incident:i,evidence:run?.steps.slice(0,count).filter(s=>s.hits.some(h=>i.evidence_hit_ids.includes(h.hit_id))).map(({frame,telemetry,hits}:Step)=>({frame,telemetry,hits}))})}>
            <small>{i.location} · {i.auto_status} · {i.evidence_hit_ids.length} {i.evidence_hit_ids.length===1?"hit":"hits"}</small>{i.title}<span>{i.reason}</span></button>)}
          {stats?.hits.map(h=><button className="lrow" key={h.hit_id} onClick={()=>show(h.title,h)}><small>Rule · {h.rule_name}</small>{h.title}</button>)}
        </div>
      </section>
    </div>
    <section><h2>Run history <small>SIMULATED · Last 12 in this tab</small></h2>
      {!history.length?<p>Completed runs appear here for comparison.</p>:<div className="lpair">
        {[left,right].map((index,j)=>{
          const r=history[index];
          if(!r)return <p key={j}>Complete another run to compare.</p>;
          const s=summary(r);
          return <article key={j}><select aria-label={j?"Baseline":"Selected run"} value={index} onChange={e=>(j?pickRight:pickLeft)(+e.target.value)}>
            {history.map((h,i)=><option key={h.completed} value={i}>{h.config.name} · {h.completed}</option>)}</select>
            <p>{s.observations} observations · {s.hits.length} hits · {s.incidents.length} incidents</p>
            <small>{r.digest.slice(0,12)} · {r.config.drone} · v{r.version}</small>
            {s.incidents.map(i=><p key={i.incident_id}>{i.title} · {i.location}</p>)}
            <button disabled={locked} onClick={()=>{choose(cases.findIndex(c=>c.name===r.config.name));load(r);seek(r.steps.length);change("Complete");recording.current=false;window.scrollTo({top:0})}}>Open snapshot</button>
          </article>
        })}</div>}
    </section>
    <section><h2>Stored simulations <small>Persisted · SIMULATED</small></h2>
      <p>Only explicitly saved simulations and previously stored missions appear here.</p>
      {storedId?<div className="lcontrols"><select aria-label="Stored simulation" value={storedId} onChange={e=>setMission(e.target.value)}>
        {stored?.map(m=><option key={m.id} value={m.id}>{m.name} · {m.id}</option>)}</select>
        <a href={"/missions/"+encodeURIComponent(storedId)}>Mission Control</a>
        <a href={"/evidence?mission="+encodeURIComponent(storedId)}>Evidence Laboratory</a>
        <a href={"/analyst?mission="+encodeURIComponent(storedId)}>AI Analyst</a>
        <a href={"/evaluations?mission="+encodeURIComponent(storedId)}>Agent Evaluations</a></div>:<p>{stored?"No stored simulations.":"Mission API unavailable."}</p>}
    </section>
    <dialog ref={drawer} aria-label="Record inspector"><h2>SIMULATED · {detail?.title}<button aria-label="Close inspector" onClick={()=>drawer.current?.close()}><X/></button></h2>
      <pre>{JSON.stringify({origin:"SIMULATED",scenario:config?.name,digest:run?.digest,data:detail?.value},null,2)}</pre>
    </dialog>
    <dialog ref={editor} aria-label="Scenario editor">
      {draft&&<form onSubmit={e=>{
        e.preventDefault();const parsed=scenario.safeParse(draft);
        if(!parsed.success){invalid("Check all fields. Site times must increase from one observation to the next.");return}
        if(cases.some(c=>c.name===parsed.data.name)){invalid("Use a unique scenario name.");return}
        const items=[...cases,parsed.data];setCases(items);reset(items.length-1);persist(items,history);editor.current?.close()
      }}>
        <h2>New scenario · SIMULATED<button type="button" aria-label="Close editor" onClick={()=>editor.current?.close()}><X/></button></h2>
        <label>Mission name<input required maxLength={80} value={draft.name} onChange={e=>edit({...draft,name:e.target.value})}/></label>
        <label>Drone ID<input required maxLength={40}  value={draft.drone} onChange={e=>edit({...draft,drone:e.target.value})}/></label>
        {draft.events.map((event,i)=><fieldset key={i}><legend>Observation {i+1}</legend>
          <label>Site time<input type="datetime-local" step="1" required value={event.time} onChange={e=>update(i,{time:e.target.value})}/></label>
          <label>Location<input required maxLength={80} value={event.location} onChange={e=>update(i,{location:e.target.value})}/></label>
          <label>Observation text<textarea required maxLength={500} value={event.text} onChange={e=>update(i,{text:e.target.value})}/></label>
          <div className="lpair">{(["battery","altitude"] as const).map(k=><label key={k}>{k==="battery"?"Battery %":"Altitude m"}<input type="number" required min="0" step={k==="battery"?1:"any"} max={k==="battery"?100:1000} value={event[k]} onChange={e=>update(i,{[k]:+e.target.value})}/></label>)}</div>
          <button type="button" disabled={draft.events.length===1} onClick={()=>edit({...draft,events:draft.events.filter((_,n)=>n!==i)})}>Remove</button>
        </fieldset>)}
        <button type="button" disabled={draft.events.length>=24||!draft.events.at(-1)?.time} onClick={()=>{
          const last=draft.events.at(-1)!;edit({...draft,events:[...draft.events,{...last,time:nextTime(last.time),text:""}]})
        }}>Add observation</button>
        <footer>{problem&&<p role="alert">{problem}</p>}<button className="main">Save scenario</button></footer>
      </form>}
    </dialog>
  </div>
}
