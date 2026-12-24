import {authorization} from "@/test/identity";
import {createHmac} from "node:crypto";
import {beforeEach,describe,expect,it,vi} from "vitest";
import {saveMission} from "./save";
const mock=vi.hoisted(()=>({read:vi.fn(),tag:vi.fn(),fetch:vi.fn(),host:"localhost:3000",
  env:{AEGIS_API_BASE_URL:"http://127.0.0.1:8766",AEGIS_API_OPERATOR_KEY:"test-only-secret"}}));
vi.mock("node:fs/promises",()=>({readFile:mock.read}));
vi.mock("@/server/env",()=>({serverEnv:()=>mock.env}));
vi.mock("next/headers",()=>({headers:()=>new Headers({host:mock.host,authorization})}));
vi.mock("next/cache",()=>({updateTag:mock.tag}));

const body={confirmed:true,digest:"a".repeat(64),config_hash:"b".repeat(64),evidence_hash:"c".repeat(64),version:2,
  config:{name:"Test",drone:"d1",events:[{time:"2026-12-17T12:00:00",text:"Clear",location:"B",altitude:5,battery:40}]}};
const mission="LAB-"+body.digest.slice(0,24);
function grant(expires=Date.now()+60000,digest=body.digest){
  const signature=createHmac("sha256",mock.env.AEGIS_API_OPERATOR_KEY)
    .update(JSON.stringify([mock.env.AEGIS_API_BASE_URL,digest,expires])).digest("hex");
  mock.read.mockResolvedValue(JSON.stringify({expires,signature}));
}

describe("Lab save boundary",()=>{
  beforeEach(()=>{
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV","development");
    vi.stubGlobal("fetch",mock.fetch);
    grant();
    return ()=>{vi.unstubAllEnvs();vi.unstubAllGlobals()};
  });
  it("allows the final millisecond only within a five-minute grant",async()=>{
    const clock=vi.spyOn(Date,"now").mockReturnValue(1000000);
    try {
      grant(1300001);
      expect((await saveMission(body)).error).toBeTruthy();
      grant(1300000);
      clock.mockReturnValue(1299999);
      mock.fetch.mockResolvedValue(Response.json({...body,mission,origin:"SIMULATED",created:false}));
      expect((await saveMission(body)).receipt?.mission).toBe(mission);
      clock.mockReturnValue(1300000);
      expect((await saveMission(body)).error).toMatch(/expired/);
      expect(mock.fetch).toHaveBeenCalledTimes(1);
    } finally { clock.mockRestore(); }
  });
  it("requires explicit confirmation",async()=>{
    expect((await saveMission({...body,confirmed:false})).error).toBeTruthy();
    expect(mock.fetch).not.toHaveBeenCalled();
  });
  it("rejects stale and unrelated approvals",async()=>{
    grant(Date.now()-1);
    expect((await saveMission(body)).error).toMatch(/expired/);
    grant(Date.now()+60000,"x".repeat(64));
    expect((await saveMission(body)).error).toMatch(/approval/);
    expect(mock.fetch).not.toHaveBeenCalled();
  });
  it("cannot issue a production write",async()=>{
    vi.stubEnv("NODE_ENV","production");
    expect((await saveMission(body)).error).toBeTruthy();
    expect(mock.fetch).not.toHaveBeenCalled();
  });
  it("posts only to the fixed route and refreshes cached reads after verification",async()=>{
    mock.fetch.mockResolvedValue(Response.json({...body,mission,origin:"SIMULATED",created:true}));
    const result=await saveMission(body);
    expect(result.receipt?.mission).toBe(mission);
    expect(mock.fetch).toHaveBeenCalledWith(mock.env.AEGIS_API_BASE_URL+"/api/v1/simulations/missions",
      expect.objectContaining({redirect:"error",method:"POST",body:expect.any(String)}));
    expect(JSON.stringify(result)).not.toContain(mock.env.AEGIS_API_OPERATOR_KEY);
    expect(mock.tag).toHaveBeenCalledWith("mission-fleet");
  });
  it("does not confirm a response for another mission",async()=>{
    mock.fetch.mockResolvedValue(Response.json({...body,mission:"OTHER",origin:"SIMULATED",created:true}));
    expect((await saveMission(body)).error).toMatch(/could not be confirmed/);
    expect(mock.tag).not.toHaveBeenCalled();
  });
});
