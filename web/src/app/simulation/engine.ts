import "server-only";
import {execFile} from "node:child_process";
import path from "node:path";
import type {Scenario,Run} from "./model";

export function engine(input:null):Promise<Scenario>;
export function engine(input:Scenario):Promise<Run>;
export function engine(input:Scenario|null){
  const cwd=path.resolve(process.cwd(),"..");
  const python=path.join(cwd,"venv",process.platform==="win32"?"Scripts/python.exe":"bin/python");
  return new Promise<Run|Scenario>((resolve,reject)=>{
    const child=execFile(python,["-I","scripts/simulation_lab.py"],{
      cwd,windowsHide:true,timeout:120000,maxBuffer:5_000_000,encoding:"utf8",
      env:{NODE_ENV:process.env.NODE_ENV,SystemRoot:process.env.SystemRoot,PATH:process.env.PATH,TEMP:process.env.TEMP}
    },(error,out)=>{
      try{
        if(error) throw error;
        resolve(JSON.parse(out));
      }catch{reject(new Error("Local simulation unavailable"))}
    });
    child.stdin?.on("error",()=>{}).end(JSON.stringify(input));
  });
}
