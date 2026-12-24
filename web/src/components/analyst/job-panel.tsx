"use client";

import { CheckCircle2, CircleAlert, Clock3, Link2, LoaderCircle, Radio, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { openInvestigation } from "@/app/analyst/actions";
import { investigationJob, outstandingJobs, type Job, type JobSummary } from "@/app/analyst/jobs";
import { formatElapsed, toolWords } from "@/lib/analyst";
import type { AnalystAnswer } from "@/server/api/schemas";

const descriptions = {
  queued: "Waiting for a worker. You can leave this page and return from History.",
  running: "The worker is investigating. Activity updates after each saved checkpoint.",
  recovering: "Resuming from saved work within the original time limit.",
  completed: "Opening the saved report…",
  cancelled: "Cancelled. Any in-flight response will be discarded.",
  failed: "No completed report was saved. Check the analyst status before starting again.",
  expired: "The execution deadline passed. Start a new investigation to try again.",
};

export function PrivateLink() {
  const [label, setLabel] = useState("Copy private link");
  return <button type="button" className="inline-flex items-center gap-1.5 text-xs text-accent-ink"
    onClick={async () => {
      try {
        await navigator.clipboard.writeText(window.location.href);
        setLabel("Link copied");
      } catch { setLabel("Copy the address bar link"); }
    }}><Link2 aria-hidden className="size-3.5" />{label}</button>;
}

export function JobPanel({ mission, id, onComplete, onClose }: {
  mission: string; id: string;
  onComplete: (answer: AnalystAnswer, created: number) => void;
  onClose: () => void;
}) {
  const [job, setJob] = useState<Job | null>(null);
  const [issue, setIssue] = useState("");
  const [notice, setNotice] = useState("");
  const [stopped, setStopped] = useState(false);
  const [cancel, setCancel] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const cancelRef = useRef(false);
  const live = job && ["queued", "running", "recovering"].includes(job.status);
  const start = job?.created;
  useEffect(() => {
    if (!start || !live) return;
    const tick = () => setElapsed(Date.now() - start * 1000);
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [start, live]);

  useEffect(() => {
    let gone = false;
    let timer: ReturnType<typeof setTimeout>;
    let failures = 0;
    const input = { missionId: mission, investigationId: id };
    function retry(seconds?: number | null) {
      failures++;
      const delay = seconds || Math.min(30, 3 * 2 ** failures);
      setIssue(seconds ? `Rate limit reached. Checking again in ${seconds}s.` :
        "Connection interrupted. Rechecking the last saved state…");
      timer = setTimeout(poll, delay * 1000);
    }
    async function poll() {
      if (gone || cancelRef.current) return;
      if (document.hidden) {
        timer = setTimeout(poll, 5000);
        return;
      }
      try {
        const result = await investigationJob({ ...input, action: "status" });
        if (gone || cancelRef.current) return;
        if (!result.ok) {
          if (result.status && [400, 401, 403, 404].includes(result.status)) {
            setStopped(true);
            setJob(null);
            setIssue("This investigation is unavailable, expired or outside your access.");
            return;
          }
          retry(result.retry);
          return;
        }
        const current = result.job;
        setJob(current);
        if (current.status === "completed") {
          const saved = await openInvestigation(input);
          if (gone || cancelRef.current) return;
          if (saved) onComplete(saved, current.created);
          else {
            setStopped(true);
            setIssue("The report could not be opened. Check your access or retry from History.");
          }
          return;
        }
        failures = 0;
        setIssue("");
        if (["queued", "running", "recovering"].includes(current.status)) {
          timer = setTimeout(poll, current.status === "queued" ? 4000 : 2500);
        }
      } catch { if (!gone && !cancelRef.current) retry(); }
    }
    void poll();
    return () => { gone = true; clearTimeout(timer); };
  }, [id, mission, epoch, onComplete]);

  async function cancelJob() {
    if (cancelRef.current) return;
    cancelRef.current = true;
    setCancel(true);
    setNotice("");
    try {
      const result = await investigationJob({ action: "cancel", missionId: mission, investigationId: id });
      if (result.ok) setJob(result.job);
      else setNotice(result.retry ? `Cancellation rate limited. Retry in ${result.retry}s.` :
        "Cancellation was not confirmed. Checking status.");
    } catch { setNotice("Cancellation was not confirmed. Checking status."); }
    finally {
      cancelRef.current = false;
      setCancel(false);
      setEpoch(v => v + 1);
    }
  }

  const p = job?.progress;
  return <section aria-label="Background investigation" className="panel min-w-0 overflow-hidden">
    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-accent-wash px-5 py-4">
      <div className="flex items-center gap-2 text-accent-ink">
        {live ? <LoaderCircle className="size-4 motion-safe:animate-spin" aria-hidden /> : <Radio className="size-4" aria-hidden />}
        <span role="status" className="text-sm font-semibold capitalize">{stopped ? "Unavailable" : job?.status ?? "Connecting"}</span>
        {live && <span className="font-mono text-xs tabular-nums">{formatElapsed(elapsed)}</span>}
      </div>
      <PrivateLink />
    </div>
    <div className="space-y-4 p-5">
      {p && <h3 className="break-words font-medium text-ink">{p.question}</h3>}
      {issue ? <p role="alert" className="text-sm text-attention">{issue}</p> :
        job && <p className="text-sm text-ink-2">
          {job.status === "recovering" && p?.retry_at
            ? ("Waiting for the provider. Earliest retry " + new Date(p.retry_at * 1000).toLocaleTimeString())
            : descriptions[job.status]}
        </p>}
      {notice && live && <p role="alert" className="text-sm text-attention">{notice}</p>}
      {p && job && <div className="grid grid-cols-3 divide-x divide-line rounded-lg border border-line py-3">
        {[[p.models, "Model calls"], [p.tools.length, "Tool results"], [p.evidence, "Evidence IDs"]].map(([n, title]) =>
          <div key={title} className="px-2 text-center"><strong className="block font-mono text-lg text-ink">{n}</strong>
            <span className="text-xs text-ink-3">{title}</span></div>)}
      </div>}
      {p && p.tools.length > 0 && <ol aria-label="Recorded tool activity" className="space-y-2">
        {p.tools.map((tool, index) => <li key={index} className="flex items-center gap-2 text-sm">
          {tool.ok ? <CheckCircle2 className="size-4 text-accent-ink" aria-hidden /> : <CircleAlert className="size-4 text-attention" aria-hidden />}
          <span>{toolWords(tool.name)}</span><span className="ml-auto text-xs text-ink-3">{tool.ok ? `${tool.count} IDs` : "Failed"}</span>
        </li>)}
      </ol>}
      {p && p.preview.length > 0 && <details>
        <summary className="cursor-pointer text-sm text-accent-ink">Evidence preview · retrieved records</summary>
        {p.preview.map(item => <div key={item.id} className="mt-2 break-words border-l-2 border-line pl-3 text-sm text-ink-2">
          <span className="block font-mono text-xs text-ink-3">{item.id}</span>{item.summary}</div>)}
      </details>}
      <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3 text-xs text-ink-3">
        <span className="font-mono">#{id.slice(0, 8)}</span>
        {job && live && <span className="inline-flex items-center gap-1"><Clock3 className="size-3" aria-hidden />
          Deadline {new Date(job.deadline * 1000).toLocaleTimeString()} · Attempt {job.attempts}</span>}
      </div>
      <div className="flex flex-wrap gap-2">
        <button className="btn btn-secondary" type="button" onClick={onClose} disabled={cancel}>
          {live ? "Leave running" : "Back to desk"}
        </button>
        {stopped && <button type="button" className="btn btn-secondary" onClick={() => {
          setStopped(false); setEpoch(v => v + 1);
        }}>Retry status</button>}
        {live && <button className="btn btn-secondary ml-auto text-danger" type="button" disabled={cancel} onClick={cancelJob}>
          <X className="size-4" aria-hidden />{cancel ? "Cancelling…" : "Cancel investigation"}
        </button>}
      </div>
    </div>
  </section>;
}

export function BackgroundHistory({ mission, open }: { mission: string; open: (id: string) => void }) {
  const [rows, setRows] = useState<JobSummary[] | null>();
  useEffect(() => {
    let active = true;
    outstandingJobs(mission).then(result => { if (active) setRows(result); })
      .catch(() => { if (active) setRows(null); });
    return () => { active = false; };
  }, [mission]);
  if (rows === null) return <p className="text-sm text-attention">Background activity unavailable.</p>;
  if (!rows?.length) return null;
  return <section className="mb-5 space-y-2"><h3 className="label">Background activity</h3>
    {rows.map(row => <button type="button" key={row.investigation_id} onClick={() => open(row.investigation_id)}
      className="flex w-full flex-wrap justify-between gap-1 rounded-lg border border-line p-3 text-sm">
      <span className="capitalize">{row.status} · #{row.investigation_id.slice(0, 8)}</span>
      <span className="text-xs text-ink-3">{new Date(row.created * 1000).toLocaleString()}</span>
    </button>)}</section>;
}
