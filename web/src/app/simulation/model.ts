import {z} from "zod";

const text = z.string().trim().min(1);
export const scenario = z.object({
  name:text.max(80), drone:text.regex(/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}$/),
  events:z.array(z.object({
    time:z.iso.datetime({local:true}).refine(t=>!t.endsWith("Z")),
    location:text.max(80), text:text.max(500),
    battery:z.number().int().min(0).max(100), altitude:z.number().min(0).max(1000)
  }).strict()).min(1).max(24)
}).strict().refine(c=>c.events.every((e,i,all)=>!i ||
 Date.parse(e.time+"Z")>Date.parse(all[i-1]!.time+"Z")), "Times must increase");
export type Scenario=z.infer<typeof scenario>;
export type Step={
  frame:{frame_id:string}; telemetry:{telemetry_id:string};
  hits:{hit_id:string;title:string;reason:string;rule_name:string}[];
  incidents:{incident_id:string;title:string;reason:string;location:string;auto_status:string;evidence_hit_ids:string[]}[]
};
export type Run={config:Scenario;origin:"SIMULATED";digest:string;mission:string;version:number;config_hash:string;evidence_hash:string;steps:Step[]};
export type Snapshot=Run & {completed:string};
export function summary(run:Run, count=run.steps.length){
  const steps=run.steps.slice(0,count);
  return {observations:steps.length,hits:steps.flatMap(s=>s.hits),incidents:steps.at(-1)?.incidents??[]};
}
export function nextTime(t:string){
  return new Date(Date.parse(t+"Z")+60000).toISOString().slice(0,19);
}
