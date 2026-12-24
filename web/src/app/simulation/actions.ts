"use server";

import {requireOperator} from "@/server/identity";
import {engine} from "./engine";
import {scenario} from "./model";

export async function templates(){
  await requireOperator();
  try{return await engine(null)}catch{return null}
}

export async function simulate(input:unknown){
  await requireOperator();
  const parsed=scenario.safeParse(input);
  if(!parsed.success) return {error:"Check the scenario fields and use strictly increasing site times."} as const;
  try{return {run:await engine(parsed.data)} as const}
  catch{return {error:"Simulation failed. Check the local Python environment and scenario values. No mission was saved."} as const}
}
