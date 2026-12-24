"use client";

import {useRef,useState} from "react";
import {useRouter} from "next/navigation";
import {Database} from "lucide-react";
import type {Run} from "./model";
import {saveMission} from "./save";

export function SavePanel({run,onStored}:{run:Run;onStored:(id:string)=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const router=useRouter();
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const [saved,setSaved]=useState("");
  const {digest,config_hash,evidence_hash,version,config}=run;
  if(!/^[a-f0-9]{64}$/.test(digest))return <p role="alert">Invalid scenario fingerprint.</p>;
  async function confirm(){
    setPending(true);setError("");
    try{
      const result=await saveMission({digest,config_hash,evidence_hash,version,config,confirmed:true});
      if(!result.receipt){setError(result.error);return}
      const id=result.receipt.mission;
      setSaved(id);
      onStored(id);
      dialog.current?.close();
      router.refresh();
    }catch{
      setError("Connection interrupted. Retry this snapshot to check whether it was saved.");
    }finally{setPending(false)}
  }
  if(saved)return <div>
    <p role="status">Persisted · SIMULATED · {saved}</p>
    <div className="lcontrols">
      <a href={"/missions/"+saved}>Mission Control</a>
      <a href={"/evidence?mission="+saved}>Evidence Laboratory</a>
      <a href={"/analyst?mission="+saved}>AI Analyst</a>
      <a href={"/evaluations?mission="+saved}>Agent Evaluations</a>
    </div>
  </div>;
  return <>
    <button onClick={()=>dialog.current?.showModal()}><Database/>Save simulation as mission</button>
    <dialog ref={dialog} aria-label="Save simulation as mission" onCancel={e=>{if(pending)e.preventDefault()}}>
      <h2>Save simulation as mission <small>SIMULATED</small></h2>
      <div className="lbody">
        <strong>{config.name}</strong>
        <p>{config.drone} · {config.events.length} observations · LAB-{digest.slice(0,24)}</p>
        <p>This stores the simulated mission, telemetry, incidents and evidence in local SQLite until administrator deletion. Reset only clears playback.</p>
        <p>To authorize this exact scenario for five minutes, run this command in the web directory on the operator machine.</p>
        <pre>node scripts/approve-simulation.mjs {digest}</pre>
        {error&&<p role="alert">{error}</p>}
        <div className="lcontrols">
          <button disabled={pending} onClick={()=>dialog.current?.close()}>Cancel</button>
          <button className="main" disabled={pending} onClick={confirm}>{pending?"Saving…":"Confirm save"}</button>
        </div>
      </div>
    </dialog>
  </>;
}
