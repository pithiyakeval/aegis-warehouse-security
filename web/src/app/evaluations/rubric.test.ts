import { describe,expect,it } from "vitest";
import { score,state,regression,type Run } from "./rubric";
import type { AgentResponse } from "@/server/api/schemas";

const test={id:"case",missionId:"mission",question:"Where?",expected:"Zone A",dataset:"suite",tools:"search_frames",ids:"f1"};
const response={answer:"ZONE A",evidence_ids:["f1"],retrieved_evidence:[{evidence_id:"f1"}],
  findings:[{evidence_ids:["f1"]}],removed_citations:[],tool_trace:[{tool:"search_frames",ok:true}],model_confidence:0.8} as unknown as AgentResponse;
const result=score(test,response);
const run={test,started:"2026-01-01",version:1,elapsed:123,result} as Run;

describe("deterministic rubric",()=>{
  it("matches ignoring case and measures model error",()=>{
    expect(result).toMatchObject({match:1,grounding:1,citations:1,tools:1,reasons:[]});
    expect(result.brier).toBeCloseTo(.04);
  });
  it("deduplicates removed IDs",()=>{
    expect(score(test,{...response,removed_citations:["x","x"]}).citations).toBe(.5);
  });
  it("rejects unsupported required citations",()=>{
    const r=score(test,{...response,retrieved_evidence:[]});
    expect(r.grounding).toBe(0);
    expect(r.reasons).toContain("Missing citation · f1");
  });
  it("does not award points for absent signals",()=>{
    expect(score({...test,tools:"",ids:""},{...response,findings:[],evidence_ids:[],model_confidence:null}))
      .toMatchObject({grounding:null,citations:null,tools:null,brier:null});
  });
  it("penalises additional tools",()=>{
    expect(score(test,{...response,tool_trace:[...response.tool_trace,{...response.tool_trace[0]!,tool:"extra"}]}).tools).toBe(.5);
  });
  it("flags failed calls even without tool assertions",()=>{
    expect(score({...test,tools:""},{...response,tool_trace:[{...response.tool_trace[0]!,ok:false}]}).reasons).toHaveLength(1);
  });
  it("detects a literal mismatch",()=>{
    expect(score(test,{...response,answer:"Zone B"}).brier).toBeCloseTo(.64);
  });
  it("keeps errors apart from checks",()=>{
    expect(state({...run,result:null})).toBe("Error");
    expect(state({...run,elapsed:null})).toBe("Unfinished");
  });
  it("limits regression to later finished attempts on the same case",()=>{
    const later={...run,started:"2026-01-02",result:null};
    expect(regression(run,later)).toBe(true);
    expect(regression(run,{...later,elapsed:null})).toBe(false);
    expect(regression(run,{...later,test:{...test,id:"other"}})).toBe(false);
    expect(regression(run,{...later,started:run.started})).toBe(false);
  });
});

it.each([{findings:[]},{evidence_ids:[]},{retrieved_evidence:[]},{removed_citations:["f1"]}])(
  "requires all citation checks even with a literal ID in prose %j", patch=>{
    const result=score(test,{...response,...patch,answer:response.answer+" f1"});
    expect(result.reasons).toContain("Missing citation · f1");
    expect(result.citations).toBe(0);
  });
