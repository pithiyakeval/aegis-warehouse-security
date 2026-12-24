import {expect,it} from "vitest";
import {scopedTotals,simulationScope} from "./mission-origin";

const mixed=[{simulated:true},{simulated:false}];
it("defaults mixed fleets to recorded and honors explicit drill scope",()=>{
  expect(simulationScope(mixed)).toBe(false);
  expect(simulationScope(mixed,"simulated")).toBe(true);
  expect(simulationScope([{simulated:true}])).toBe(true);
  expect(simulationScope([{simulated:true}],"recorded")).toBe(false);
});
it("excludes simulated incidents and pending reviews from recorded totals",()=>{
  expect(scopedTotals([{id:"sim",incidents:100,awaiting:50},{id:"real",incidents:1,awaiting:0}],
    new Set(["real"]))).toEqual({incidents:1,awaiting:0});
  expect(scopedTotals(null,new Set())).toBeNull();
});

it.each([undefined,"recorded","simulated"])("isolates labelled fixture totals for %s",source=>{
  const fixture=[
    {id:"SIMULATED-test",simulated:true,incidents:300,awaiting:200},
    {id:"RECORDED-test",simulated:false,incidents:2,awaiting:1},
  ];
  const ids=new Set(fixture.filter(m=>m.simulated===simulationScope(fixture,source)).map(m=>m.id));
  expect(scopedTotals(fixture,ids)).toEqual(source==="simulated"?
    {incidents:300,awaiting:200}:{incidents:2,awaiting:1});
});
