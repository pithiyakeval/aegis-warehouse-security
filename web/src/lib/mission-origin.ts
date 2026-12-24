/** Keep training data out of recorded operational totals. A simulation-only
 * archive remains explorable, with an explicit SIMULATED scope. */
export function simulationScope(missions: readonly {simulated:boolean}[], source?:string|null) {
  if (source === "recorded") return false;
  if (source === "simulated") return true;
  return missions.length > 0 && missions.every(m => m.simulated);
}

export function scopedTotals(rows: readonly {id:string; incidents:number; awaiting:number}[]|null, ids:Set<string>) {
  if (!rows) return null;
  return rows.reduce((totals,row)=>{
    if (ids.has(row.id)) {
      totals.incidents+=row.incidents;
      totals.awaiting+=row.awaiting;
    }
    return totals;
  },{incidents:0,awaiting:0});
}
