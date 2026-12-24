import { authorization } from "@/test/identity";
vi.mock("next/headers", () => ({ headers: async () => new Headers({ authorization }) }));
import { beforeEach, expect, it, vi } from "vitest";
import { evaluate, registerCase } from "./actions";
import { askAnalyst } from "../analyst/actions";
import { read, save } from "./store";

vi.mock("../analyst/actions",()=>({askAnalyst:vi.fn()}));
vi.mock("./store",()=>({read:vi.fn(),save:vi.fn()}));
const fields={dataset:"checks",question:"What happened?",missionId:"mission",expected:"event",tools:"",ids:""};
const item={...fields,id:"3401320a-2424-4337-aa05-e84297da2392"};
beforeEach(()=>{vi.resetAllMocks();vi.mocked(read).mockResolvedValue(item)});

it("rejects path traversal before reading",async()=>{
  await expect(evaluate("../case")).rejects.toThrow();
  expect(read).not.toHaveBeenCalled();
});
it("blocks malformed missions and empty expectations",async()=>{
  await expect(registerCase({...fields,missionId:"../x"})).rejects.toThrow();
  await expect(registerCase({...fields,expected:" "})).rejects.toThrow();
  expect(save).not.toHaveBeenCalled();
});
it("stores trimmed case definitions",async()=>{
  const record=await registerCase({...fields,dataset:" checks "});
  expect(record).toMatchObject(fields);
  expect(save).toHaveBeenCalledWith(record);
});
it("records an attempt before execution and sanitises thrown errors",async()=>{
  vi.mocked(askAnalyst).mockRejectedValue(new Error("private diagnostic"));
  const run=await evaluate(item.id);
  expect(save).toHaveBeenCalledBefore(vi.mocked(askAnalyst));
  expect(askAnalyst).toHaveBeenCalledWith({missionId:item.missionId,question:item.question,conversation:null});
  expect(save).toHaveBeenCalledTimes(2);
  expect(run.error).toBe("Evaluation interrupted");
  expect(JSON.stringify(run)).not.toContain("private diagnostic");
});
it("never calls Analyst when initial persistence fails",async()=>{
  vi.mocked(save).mockRejectedValue(new Error("disk"));
  await expect(evaluate(item.id)).rejects.toThrow("disk");
  expect(askAnalyst).not.toHaveBeenCalled();
});

it.each(["INTERRUPTED","NO_VALID_ANSWER","timeout","Mission mismatch"])(
  "retains the attempt without scoring %s",async status=>{
    const response={mission_id:status==="Mission mismatch"?"other":item.missionId,status};
    const reply=status==="timeout"?{ok:false,failure:{kind:status,partial:null,requestId:null}}:
      {ok:true,answer:{response},requestId:null};
    vi.mocked(askAnalyst).mockResolvedValue(reply as Awaited<ReturnType<typeof askAnalyst>>);
    const run=await evaluate(item.id);
    expect(run).toMatchObject({error:status,result:null,version:2});
    expect(save).toHaveBeenLastCalledWith(run);
    if(status==="Mission mismatch") expect(run.response).toBeNull();
  });
