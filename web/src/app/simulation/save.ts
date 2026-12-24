"use server";

import { createHmac } from "node:crypto";
import { readFile } from "node:fs/promises";
import { headers } from "next/headers";
import { updateTag } from "next/cache";
import { z } from "zod";
import { serverEnv } from "@/server/env";
import { authenticate } from "@/server/identity";
import { scenario } from "./model";

const hash=z.string().regex(/^[a-f0-9]{64}$/);
const fingerprints=z.object({digest:hash,config_hash:hash,evidence_hash:hash,version:z.number().int()});
const request=fingerprints.extend({config:scenario,confirmed:z.literal(true)}).strict();
const receipt=fingerprints.extend({origin:z.literal("SIMULATED"),mission:z.string(),created:z.boolean()});

export async function saveMission(input: unknown) {
  const parsed=request.safeParse(input);
  if(!parsed.success) return {error:"Invalid snapshot. Run this scenario again."} as const;
  const body=parsed.data;
  const identity=(await headers()).get("authorization");
  if(!identity || !authenticate(identity)?.own.has("LAB-"+body.digest.slice(0,24)))
    return {error:"Access denied."} as const;
  const host=(await headers()).get("host");
  if(process.env.NODE_ENV!=="development" || !/^(localhost|127\.0\.0\.1):\d+$/.test(host??""))
    return {error:"Saving requires a local development workstation."} as const;
  const env=serverEnv();
  const base=env.AEGIS_API_BASE_URL.replace(/\/$/,"");
  const key=env.AEGIS_API_OPERATOR_KEY;
  if(!key || !/^http:\/\/127\.0\.0\.1:\d+$/.test(base))
    return {error:"A local API and operator key are required."} as const;
  try {
    const {expires,signature}=JSON.parse(await readFile(".lab-grants/"+body.digest,"utf8"));
    const expected=createHmac("sha256",key).update(JSON.stringify([base,body.digest,expires])).digest("hex");
    const now=Date.now();
    if(!Number.isSafeInteger(expires)||expires<=now||expires>now+300000||signature!==expected) throw Error();
  } catch {
    return {error:"Operator approval missing or expired. Run the approval command and try again."} as const;
  }
  try {
    const response=await fetch(base+"/api/v1/simulations/missions",{
      method:"POST",redirect:"error",cache:"no-store",signal:AbortSignal.timeout(30000),
      headers:{"X-Aegis-Identity":identity,Authorization:"Bearer "+key,"Content-Type":"application/json"},body:JSON.stringify(body)
    });
    if(response.status===409) return {error:"Fingerprint or mission conflict. Re-run the scenario before retrying."} as const;
    if([401,403,404].includes(response.status)) return {error:"Local operator access or simulation import is unavailable."} as const;
    if(!response.ok) throw Error();
    const result=receipt.parse(await response.json());
    if(result.mission!=="LAB-"+body.digest.slice(0,24)||result.digest!==body.digest||
       result.config_hash!==body.config_hash||result.evidence_hash!==body.evidence_hash||
       result.version!==body.version) throw Error();
    updateTag("mission-fleet");
    return {receipt:result} as const;
  } catch {
    return {error:"Save could not be confirmed. Retry the same snapshot to recover its receipt."} as const;
  }
}
