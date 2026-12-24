import { authorization } from "@/test/identity";
vi.mock("next/headers", () => ({ headers: async () => new Headers({ authorization }) }));
import {expect,it,vi} from "vitest";
import {scenario,nextTime} from "./model";
import {simulate,templates} from "./actions";
import {engine} from "./engine";
vi.mock("./engine",()=>({engine:vi.fn()}));

const event={time:"2026-12-06T23:59:00",location:"Gate A",text:"Gate clear",battery:50,altitude:10};
const config={name:"Test",drone:"drone-01",events:[event]};
it("advances site time across midnight",()=>{
  expect(nextTime(event.time)).toBe("2026-12-07T00:00:00");
});
it("allows one observation",()=>expect(scenario.parse(config)).toEqual(config));
it.each([{battery:101},{battery:-1},{altitude:-1},{location:" "},{text:""},{time:"2026-12-06T23:59:00Z"}])("rejects invalid observation %o",fields=>{
  expect(scenario.safeParse({...config,events:[{...event,...fields}]}).success).toBe(false);
});
it("does not execute malformed or oversized scripts",async()=>{
  for(const events of [[],[event,event],Array(25).fill(event)]){
    expect((await simulate({...config,events})).error).toBeTruthy();
  }
  expect(engine).not.toHaveBeenCalled();
});
it("keeps engine diagnostics private",async()=>{
  vi.mocked(engine).mockRejectedValue(new Error("private diagnostic"));
  expect(await templates()).toBeNull();
  const result=await simulate(config);
  expect(result.error).toContain("failed");
  expect(result.error).not.toContain("private");
});
