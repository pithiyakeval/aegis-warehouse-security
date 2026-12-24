"use client";

import { ArrowUp, History, MessageSquarePlus, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  type AnalystFailureView, type AnalystResult, type SavedSummary, askAnalyst, resumeInvestigation,
  savedInvestigations, openInvestigation,
} from "@/app/analyst/actions";
import { AnswerCard, EvidenceDrawer, FailureCard, Processing } from "@/components/analyst/answer";
import { investigationJob } from "@/app/analyst/jobs";
import { BackgroundHistory, JobPanel, PrivateLink } from "@/components/analyst/job-panel";
import { Inspector, type InspectorTab } from "@/components/analyst/inspector";
import { Drawer } from "@/components/ui/drawer";
import { ProvenanceTag, StateDot } from "@/components/ui/marks";
import {
  composeQuestion,
  evidenceIndex,
  type EvidenceFact,
  type Focus,
  followUpTemplates,
  MAX_QUESTION_CHARS,
  questionProblem,
  reportText,
  toolWords,
} from "@/lib/analyst";
import { cn } from "@/lib/cn";
import type { Level } from "@/lib/vocabulary";
import type { AgentResponse, AnalystAnswer, Conversation } from "@/server/api/schemas";

// ------------------------------------------------------------------ props (from the server page)

export interface DeskMission {
  id: string;
  name: string;
  simulated: boolean;
  status: string;
  frames: number;
  incidents: { id: string; level: Level; title: string; location: string }[];
}

export interface DeskCapability {
  canAsk: boolean;
  reason: string | null;
  probed: boolean;
  provider: string | null;
  model: string | null;
  detail: string | null;
  notice: string | null;
  fallback: { provider: string; model: string; ready: boolean | null; detail: string | null } | null;
  tools: string[];
  maxRounds: number | null;
  maxToolCalls: number | null;
  modelTimeoutSeconds: number | null;
  waitLimitMs: number | null;
  rateLimitPerMinute: number | null;
  statusRequestId: string | null;
}

// ------------------------------------------------------------------ state: this tab only

type Turn = {
  key: string;
  question: string; // as typed
  focus: Focus;
  startedAt: number;
  backgroundId?: string;
} & (
  | { state: "pending" }
  | { state: "abandoned" }
  | { state: "answered"; response: AgentResponse; requestId: string | null; stored?: boolean; sessionOnly?: boolean }
  | { state: "failed"; failure: AnalystFailureView }
);

interface Thread {
  key: string;
  missionId: string;
  conversation: Conversation | null;
  turns: Turn[];
}

/** Opening questions (the interface's, as in the Streamlit analyst). The answers are never scripted. */
const STARTING_POINTS = [
  "Summarise this mission: the most important events, incidents and their severity.",
  "What happened during this mission, and how serious was it?",
  "Were any vehicles or people seen repeatedly during this mission?",
  "Which evidence supports your most serious finding?",
];

let sequence = 0;
const nextKey = (prefix: string) => `${prefix}-${Date.now().toString(36)}-${(sequence += 1)}`;

function responseOf(turn: Turn): AgentResponse | null {
  if (turn.state === "answered") return turn.response;
  if (turn.state === "failed") return turn.failure.partial;
  return null;
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function AnalystDesk({
  missions,
  initialMission,
  initialFocus,
  initialJob,
  worker,
  capability,
  incidentsReadable,
}: {
  missions: DeskMission[];
  initialMission: string;
  initialFocus: Focus;
  initialJob?: string;
  worker?: string;
  capability: DeskCapability;
  incidentsReadable: boolean;
}) {
  const [missionId, setMissionId] = useState(initialMission);
  const [focus, setFocus] = useState<Focus>(initialFocus);
  const [threads, setThreads] = useState<Thread[]>(() => [
    { key: nextKey("thread"), missionId: initialMission, conversation: null, turns: [] },
  ]);
  const [activeKey, setActiveKey] = useState(() => threads[0]?.key ?? "");
  const [selectedTurn, setSelectedTurn] = useState<string | null>(null);
  const [tab, setTab] = useState<InspectorTab>("findings");
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [evidenceId, setEvidenceId] = useState<string | null>(null);
  const [tracking, setTracking] = useState<{ id: string; append: boolean } | null>(
    initialJob ? { id: initialJob, append: false } : null,
  );
  const [submitting, setSubmitting] = useState(false);
  const submission = useRef<{ input: string; key: string } | null>(null);
  const sending = useRef(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [resuming, setResuming] = useState<string | null>(null);
  const [resumeStartedAt, setResumeStartedAt] = useState<number | null>(null);
  // A failed resume of an answered turn keeps that turn's evidence-only answer and says why beside it.
  const [resumeProblem, setResumeProblem] = useState<{ key: string; message: string } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const pendingKey = useRef<string | null>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const inspectorRef = useRef<HTMLElement>(null);

  const mission = missions.find((m) => m.id === missionId) ?? missions[0];
  const thread = threads.find((t) => t.key === activeKey) ?? threads[0];
  const turns = useMemo(() => thread?.turns ?? [], [thread]);
  const pending = submitting || threads.some((t) => t.turns.some((turn) => turn.state === "pending"));
  const answeredTurns = turns.filter((t) => responseOf(t));
  const selected =
    turns.find((t) => t.key === selectedTurn && responseOf(t)) ?? answeredTurns[answeredTurns.length - 1] ?? null;
  const selectedResponse = selected ? responseOf(selected) : null;
  const selectedIndex = selected ? turns.indexOf(selected) + 1 : 0;

  const facts = useMemo(
    () => (selectedResponse ? evidenceIndex(selectedResponse.findings, selectedResponse.retrieved_evidence) : new Map<string, EvidenceFact>()),
    [selectedResponse],
  );
  const known = useMemo(() => new Set(selectedResponse?.evidence_ids ?? []), [selectedResponse]);
  // Every record any answer in this thread retrieved: a citation anywhere can open its fact.
  const threadFacts = useMemo(() => {
    const all = new Map<string, EvidenceFact>();
    for (const t of turns) {
      const r = responseOf(t);
      if (r) for (const [id, fact] of evidenceIndex(r.findings, r.retrieved_evidence)) if (!all.has(id)) all.set(id, fact);
    }
    return all;
  }, [turns]);
  const openFact = evidenceId ? (threadFacts.get(evidenceId) ?? null) : null;
  const citedBy = useMemo(() => {
    if (!evidenceId) return [];
    const titles: string[] = [];
    for (const t of turns) for (const f of responseOf(t)?.findings ?? []) if (f.evidence_ids.includes(evidenceId)) titles.push(f.title);
    return titles;
  }, [evidenceId, turns]);

  const linkedJob = tracking?.id ?? turns.at(-1)?.backgroundId;
  // Include only the opaque run ID, never a question, credential or evidence text.
  useEffect(() => {
    const url = new URL(window.location.href);
    url.searchParams.set("mission", missionId);
    if (linkedJob) url.searchParams.set("job", linkedJob);
    else url.searchParams.delete("job");
    if (focus) url.searchParams.set("focus", focus.id);
    else url.searchParams.delete("focus");
    window.history.replaceState(window.history.state, "", url);
  }, [missionId, focus, linkedJob]);

  const scrollToTurn = useCallback((key: string) => {
    requestAnimationFrame(() =>
      document.getElementById(`turn-${key}`)?.scrollIntoView?.({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" }),
    );
  }, []);

  const updateTurn = useCallback((threadKey: string, turnKey: string, update: (turn: Turn) => Turn, conversation?: Conversation | null) => {
    setThreads((all) =>
      all.map((t) =>
        t.key !== threadKey
          ? t
          : {
              ...t,
              conversation: conversation === undefined ? t.conversation : conversation,
              turns: t.turns.map((turn) => (turn.key === turnKey ? update(turn) : turn)),
            },
      ),
    );
  }, []);

  const settle = useCallback(
    (threadKey: string, turnKey: string, result: AnalystResult) => {
      if (pendingKey.current !== turnKey && pendingKey.current !== `resume:${turnKey}`) {
        const requestId = result.ok ? result.requestId : result.failure.requestId;
        console.info("analyst lifecycle", {
          event: "late_response_ignored",
          turnId: turnKey,
          requestId: requestId && /^[a-f0-9]{32}$/.test(requestId) ? requestId : null,
        });
        return;
      }
      pendingKey.current = null;
      if (result.ok) {
        updateTurn(
          threadKey,
          turnKey,
          (turn) => ({ ...turn, state: "answered", response: result.answer.response, requestId: result.requestId,
            stored: result.answer.stored, sessionOnly: result.answer.session_only }),
          result.answer.stored === false && !result.answer.session_only ? null : result.answer.conversation,
        );
        setSelectedTurn(turnKey);
        setTab("findings");
        setAnnouncement("The analyst answered. Its findings are in the inspector.");
      } else {
        updateTurn(threadKey, turnKey, (turn) => ({ ...turn, state: "failed", failure: result.failure }));
        setSelectedTurn(turnKey);
        setAnnouncement(`The question was not answered: ${result.failure.message}`);
      }
    },
    [updateTurn],
  );

  const showReport = useCallback((answer: AnalystAnswer, created: number) => {
    const turn: Turn = { key: nextKey("turn"), question: answer.response.question, focus: null,
      startedAt: created * 1000, state: "answered", stored: answer.stored,
      sessionOnly: answer.session_only, response: answer.response, requestId: null, backgroundId: tracking?.id === answer.response.investigation_id ? tracking?.id : undefined };
    if (tracking?.append && turn.backgroundId) {
      setThreads(all => all.map(t => t.key === activeKey
        ? { ...t, conversation: answer.conversation, turns: [...t.turns, turn] } : t));
    } else {
      const restored = { key: nextKey("thread"), missionId, conversation: answer.conversation, turns: [turn] };
      setThreads(all => [...all, restored]);
      setActiveKey(restored.key);
    }
    setTracking(null);
    setSelectedTurn(turn.key);
    setFocus(null);
    setTab("findings");
    setHistoryOpen(false);
    setAnnouncement("Report ready. Open the inspector to review citations.");
    scrollToTurn(turn.key);
  }, [activeKey, missionId, scrollToTurn, tracking]);

  async function queue() {
    if (!thread || pending || sending.current || tracking || resuming || !capability.canAsk) return;
    const problem = questionProblem(draft, focus);
    if (problem) { setProblem(problem); return; }
    const question = composeQuestion(draft, focus);
    const input = JSON.stringify([thread.key, thread.turns.length, question]);
    sending.current = true;
    setSubmitting(true);
    setProblem(null);
    try {
      if (submission.current?.input !== input) submission.current = { input, key: crypto.randomUUID() };
      const result = await investigationJob({ action: "submit", missionId, question,
        conversation: thread.conversation, requestKey: submission.current.key });
      if (!result.ok) {
        setProblem(result.retry ? `Rate limit reached. Retry in ${result.retry}s.` :
          result.status === 403 ? "Access denied or the conversation expired. Check the mission." :
          result.status === 409 ? "Queue busy or request conflict. Check History before retrying." :
          "Submission not confirmed. Check History or retry this background request.");
        return;
      }
      submission.current = null;
      setDraft("");
      setTracking({ id: result.job.investigation_id, append: true });
      setAnnouncement("Background investigation accepted.");
    } catch {
      setProblem("Connection interrupted. Check History or retry the same background request.");
    } finally { sending.current = false; setSubmitting(false); }
  }

  function send(text: string) {
    if (!thread || !mission || sending.current || tracking) return;
    const issue = !capability.canAsk ? capability.reason : questionProblem(text, focus);
    if (issue) {
      setProblem(issue);
      return;
    }
    setProblem(null);
    const turn: Turn = { key: nextKey("turn"), question: text.trim(), focus, startedAt: Date.now(), state: "pending" };
    const threadKey = thread.key;
    setThreads((all) => all.map((t) => (t.key === threadKey ? { ...t, turns: [...t.turns, turn] } : t)));
    setDraft("");
    pendingKey.current = turn.key;
    setAnnouncement("Investigating. This can take minutes on a local model.");
    scrollToTurn(turn.key);
    askAnalyst({ missionId: thread.missionId, question: composeQuestion(text, focus), conversation: thread.conversation })
      .then((result) => settle(threadKey, turn.key, result))
      .catch(() =>
        settle(threadKey, turn.key, {
          ok: false,
          failure: {
            kind: "unreachable",
            status: null,
            code: null,
            message: "This page lost contact with its server before the answer arrived.",
            requestId: null,
            retryAfterSeconds: null,
            investigationId: null,
            resumable: false,
            partial: null,
          },
        }),
      );
  }

  function resume(turn: Turn, investigationId: string) {
    if (!thread) return;
    const threadKey = thread.key;
    setResuming(turn.key);
    setResumeStartedAt(Date.now());
    setResumeProblem(null);
    pendingKey.current = `resume:${turn.key}`;
    resumeInvestigation({ missionId: thread.missionId, investigationId })
      .then((result) => {
        if (!result.ok && turn.state === "answered") {
          if (pendingKey.current !== `resume:${turn.key}`) return;
          pendingKey.current = null;
          setResumeProblem({ key: turn.key, message: result.failure.message });
          setAnnouncement(`The answer was not written: ${result.failure.message}`);
          return;
        }
        settle(threadKey, turn.key, result);
      })
      .catch(() => {
        pendingKey.current = null;
        setAnnouncement("This page lost contact with its server; the investigation may still be kept.");
      })
      .finally(() => setResuming(null));
  }

  function stopWaiting(turn: Turn) {
    if (!thread) return;
    // Local wait cancellation only. No API cancellation is implied.
    console.info("analyst lifecycle", { event: "client_wait_cancelled", turnId: turn.key });
    pendingKey.current = null;
    updateTurn(thread.key, turn.key, (t) => ({ ...t, state: "abandoned" }));
    setAnnouncement("Stopped waiting. The API may still finish this investigation; its answer will not be shown.");
  }

  function chooseMission(id: string) {
    if (id === missionId) return;
    setTracking(null);
    setMissionId(id);
    setFocus(null);
    const existing = [...threads].reverse().find((t) => t.missionId === id);
    if (existing) setActiveKey(existing.key);
    else startThread(id);
    setSelectedTurn(null);
  }

  function startThread(id = missionId) {
    setTracking(null);
    const fresh: Thread = { key: nextKey("thread"), missionId: id, conversation: null, turns: [] };
    setThreads((all) => [...all, fresh]);
    setActiveKey(fresh.key);
    setSelectedTurn(null);
    setProblem(null);
    composer.current?.focus();
  }

  function inspect(turn: Turn) {
    setSelectedTurn(turn.key);
    if (window.matchMedia("(max-width: 1279px)").matches) {
      inspectorRef.current?.scrollIntoView?.({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
    }
  }

  function copy(response: AgentResponse) {
    const text = reportText(response, mission?.name ?? response.mission_id);
    navigator.clipboard?.writeText(text).then(
      () => setAnnouncement("The report was copied as text."),
      () => setAnnouncement("The report could not be copied: the browser refused clipboard access."),
    );
  }

  const bounds = [
    capability.maxRounds ? `up to ${capability.maxRounds} rounds` : null,
    capability.maxToolCalls ? `${capability.maxToolCalls} tool executions` : null,
    capability.modelTimeoutSeconds ? `${capability.modelTimeoutSeconds} s per model call` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const lastAnswer = [...turns].reverse().find((t) => t.state === "answered");
  const followUps = lastAnswer && lastAnswer.state === "answered" ? followUpTemplates(lastAnswer.response.findings) : [];
  const focusIncident = focus?.kind === "incident" ? mission?.incidents.find((i) => i.id === focus.id) : null;
  const hasAnswered = Boolean(thread?.conversation);

  return (
    <div className="flex flex-col gap-5">
      <p className="sr-only" role="status" aria-live="polite">
        {announcement}
      </p>

      {/* ------------------------------------------------------------ scope */}
      <section aria-label="Investigation scope" className="panel grid gap-4 p-4 md:grid-cols-2 md:items-end md:p-5 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_auto]">
        <div className="flex min-w-0 flex-col gap-1.5">
          <label htmlFor="analyst-mission" className="label">
            Mission
          </label>
          <select
            id="analyst-mission"
            className="field w-full min-w-0"
            value={missionId}
            onChange={(e) => chooseMission(e.target.value)}
            disabled={pending}
          >
            {missions.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id} · {m.name}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 flex-col gap-1.5">
          <label htmlFor="analyst-focus" className="label">
            Focus · optional
          </label>
          <select
            id="analyst-focus"
            className="field w-full min-w-0"
            value={focus?.id ?? ""}
            onChange={(e) => {
              const id = e.target.value;
              setFocus(id ? { kind: "incident", id } : null);
            }}
            disabled={pending || !mission?.incidents.length}
          >
            <option value="">The whole mission</option>
            {focus && focus.kind === "evidence" ? <option value={focus.id}>Evidence {focus.id}</option> : null}
            {mission?.incidents.map((i) => (
              <option key={i.id} value={i.id}>
                {i.id.replace(`${mission.id}-`, "")} · {i.level} · {i.title}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-wrap gap-2 md:col-span-2 xl:col-span-1">
          <button type="button" className="btn btn-secondary" disabled={pending || Boolean(resuming)} onClick={() => setHistoryOpen(true)}>
            <History aria-hidden="true" className="size-4" />
            History
            <span className="font-mono text-xs text-ink-3">{threads.filter((t) => t.turns.length).length}</span>
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => startThread()} disabled={pending || !turns.length}>
            <MessageSquarePlus aria-hidden="true" className="size-4" />
            New investigation
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-line pt-3 text-xs md:col-span-2 xl:col-span-3">
          <span className="flex items-center gap-2 text-ink-2">
            <StateDot tone={capability.canAsk ? "ok" : capability.probed ? "attention" : "offline"} />
            {capability.provider && capability.provider !== "none" ? (
              <>
                <span className="capitalize">{capability.provider}</span>
                <span className="font-mono text-ink-3">{capability.model}</span>
              </>
            ) : (
              "No language model configured"
            )}
            <span className="text-ink-4">·</span>
            {capability.canAsk ? "ready, probed now" : capability.probed ? "not ready" : "not probed from here"}
          </span>
          {capability.fallback ? (
            <span className="text-ink-3">
              fallback <span className="capitalize">{capability.fallback.provider}</span>
              {capability.fallback.ready === null ? " (not probed)" : capability.fallback.ready ? " (ready)" : " (not ready)"}
            </span>
          ) : null}
          <span className="text-ink-4">
            Scope: one mission. A focus is sent as part of the question{focusIncident ? "" : ""}; the API has no finer scope.
          </span>
          {mission?.simulated ? <ProvenanceTag kind="simulated" /> : null}
        </div>
        {!incidentsReadable ? (
          <p className="text-xs text-attention md:col-span-2 xl:col-span-3">The incident list could not be read, so no focus can be chosen.</p>
        ) : null}
      </section>

      {!capability.canAsk && capability.reason ? (
        <div role="note" className="rounded-[var(--radius-panel)] border border-attention/30 px-5 py-4 text-sm">
          <p className="font-medium text-ink">Questions cannot be sent from this desk</p>
          <p className="mt-1 text-ink-2">{capability.reason}</p>
          {capability.statusRequestId ? <p className="mt-1 font-mono text-[0.6875rem] text-ink-4">request {capability.statusRequestId}</p> : null}
        </div>
      ) : null}
      {capability.notice ? <p className="text-xs text-attention">{capability.notice}</p> : null}

      {/* ------------------------------------------------------------ conversation and inspector */}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_25rem] xl:items-start">
        <section aria-label="Investigation" className="flex min-w-0 flex-col gap-5">
          {tracking ? (
            <JobPanel key={tracking.id} mission={missionId} id={tracking.id} onComplete={showReport}
              onClose={() => setTracking(null)} />
          ) : turns.length === 0 ? (
            <Opening
              mission={mission}
              capability={capability}
              onPick={(q) => {
                setDraft(q);
                composer.current?.focus();
              }}
            />
          ) : (
            <ol className="flex flex-col gap-8" aria-label="Questions and answers">
              {turns.map((turn, i) => (
                <li key={turn.key} id={`turn-${turn.key}`} className="analyst-enter flex scroll-mt-24 flex-col gap-3">
                  <div className="flex items-start gap-3">
                    <span className="mt-0.5 font-mono text-[0.6875rem] text-ink-4">Q{i + 1}</span>
                    <div className="min-w-0">
                      <p className="text-[0.9375rem] leading-relaxed text-ink">{turn.question}</p>
                      {turn.focus ? (
                        <p className="mt-1 font-mono text-[0.6875rem] text-ink-3">
                          focus · {turn.focus.id} <span className="font-sans text-ink-4">(sent with the question)</span>
                        </p>
                      ) : null}
                    </div>
                  </div>
                  {resuming === turn.key && resumeStartedAt !== null ? (
                    <Processing
                      resuming
                      startedAt={resumeStartedAt}
                      waitLimitMs={capability.waitLimitMs}
                      bounds={null}
                      onStop={() => {
                        pendingKey.current = null;
                        setResuming(null);
                        setAnnouncement("Stopped waiting. The API may still write this answer; it will not be shown.");
                      }}
                    />
                  ) : null}
                  {turn.state === "pending" ? (
                    <Processing startedAt={turn.startedAt} waitLimitMs={capability.waitLimitMs} bounds={bounds || null} onStop={() => stopWaiting(turn)} />
                  ) : turn.state === "abandoned" ? (
                    <p className="rounded-[var(--radius-panel)] border border-dashed border-line-strong px-5 py-4 text-sm text-ink-3">
                      You stopped waiting. The API may still finish this investigation; check saved history for the result.
                    </p>
                  ) : turn.state === "answered" ? (
                    <>
                      {turn.sessionOnly ? (
                        <p role="status" className="text-sm text-attention">Session only. A server restart will clear this answer.</p>
                      ) : turn.stored === false ? (
                        <p role="alert" className="text-sm text-attention">
                          This answer was not saved. Copy it before leaving. Your next question starts without this context.
                        </p>
                      ) : turn.stored ? <p className="text-xs text-ink-3">Saved to your private mission history.</p> : null}
                      {turn.backgroundId && linkedJob === turn.backgroundId && <PrivateLink key={turn.backgroundId} />}
                      <AnswerCard
                        response={turn.response}
                        requestId={turn.requestId}
                        known={new Set(turn.response.evidence_ids)}
                        facts={evidenceIndex(turn.response.findings, turn.response.retrieved_evidence)}
                        onOpenEvidence={setEvidenceId}
                        onInspect={() => inspect(turn)}
                        onCopy={() => copy(turn.response)}
                        onResume={
                          turn.response.resumable && turn.response.investigation_id
                            ? () => resume(turn, turn.response.investigation_id)
                            : null
                        }
                        resuming={resuming === turn.key}
                        selected={selected?.key === turn.key}
                      />
                      {resumeProblem?.key === turn.key ? (
                        <p role="alert" className="rounded-[var(--radius-panel)] border border-attention/35 bg-attention/5 px-5 py-3 text-sm text-ink-2">
                          The answer was not written: {resumeProblem.message} The evidence above is unchanged.
                        </p>
                      ) : null}
                    </>
                  ) : (
                    <FailureCard
                      failure={turn.failure}
                      resuming={resuming === turn.key}
                      onResume={
                        turn.failure.resumable && turn.failure.investigationId
                          ? () => resume(turn, turn.failure.investigationId as string)
                          : null
                      }
                      onRetry={
                        turn.failure.kind === "invalid_request"
                          ? null
                          : () => {
                              setDraft(turn.question);
                              composer.current?.focus();
                            }
                      }
                    />
                  )}
                </li>
              ))}
            </ol>
          )}

          {followUps.length && !pending && !tracking ? (
            <div aria-label="Ask next" role="group" className="flex flex-col gap-2">
              <p className="label">Ask next · question templates from this answer&apos;s findings</p>
              <div className="flex flex-wrap gap-2">
                {followUps.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => {
                      setDraft(q);
                      composer.current?.focus();
                    }}
                    className="rounded-full border border-line-strong px-3 py-1.5 text-left text-xs text-ink-2 transition-colors hover:border-accent/50 hover:text-ink"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {!tracking && <Composer
            onQueue={worker && worker !== "unavailable" && !resuming ? queue : undefined}
            workerRecent={worker === "recent"}
            submitting={submitting}
            ref={composer}
            value={draft}
            onChange={(v) => {
              setDraft(v);
              if (problem) setProblem(null);
            }}
            onSend={() => send(draft)}
            disabled={!capability.canAsk || pending}
            pending={pending}
            followUp={hasAnswered}
            focus={focus}
            onClearFocus={() => setFocus(null)}
            problem={problem}
            reason={capability.canAsk ? null : capability.reason}
          />}
        </section>

        <aside
          ref={inspectorRef}
          aria-label="Inspector"
          className="panel min-w-0 scroll-mt-24 xl:sticky xl:top-[calc(var(--context-top)+1rem)] xl:max-h-[calc(100dvh-var(--context-top)-2rem)] xl:overflow-y-auto"
        >
          <Inspector
            response={selectedResponse}
            index={selectedIndex}
            missionName={mission?.name ?? ""}
            requestId={selected?.state === "answered" ? selected.requestId : selected?.state === "failed" ? selected.failure.requestId : null}
            known={known}
            facts={facts}
            tab={tab}
            onTab={setTab}
            onOpenEvidence={setEvidenceId}
          />
        </aside>
      </div>

      <EvidenceDrawer fact={openFact} citedBy={citedBy} onClose={() => setEvidenceId(null)} />

      <Drawer
        open={historyOpen}
        onOpenChange={setHistoryOpen}
        eyebrow="Private mission history"
        title="Investigation history"
        description="Reopen a saved result for the selected mission or return to a conversation in this tab."
      >
        {historyOpen && worker && worker !== "unavailable" && <BackgroundHistory key={missionId}
          mission={missionId} open={id => { setTracking({ id, append: false }); setHistoryOpen(false); }} />}
        <SavedRuns key={missionId} missionId={missionId} onSelect={(answer, savedAt) => {
          setTracking(null);
          showReport(answer, savedAt);
        }} />
        <p className="label my-3">In this tab</p>
        <InvestigationHistory threads={threads} missions={missions} activeKey={thread?.key ?? ""} onOpen={(t) => {
          setTracking(null);
          setActiveKey(t.key);
          setMissionId(t.missionId);
          setFocus(null);
          setSelectedTurn(null);
          setHistoryOpen(false);
        }} />
      </Drawer>
    </div>
  );
}

// ------------------------------------------------------------------ pieces

function SavedRuns({ missionId, onSelect }: {
  missionId: string;
  onSelect: (answer: AnalystAnswer, savedAt: number) => void;
}) {
  const [items, setItems] = useState<SavedSummary[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  async function load(row?: SavedSummary) {
    setBusy(true);
    setError(false);
    try {
      if (row) {
        const answer = await openInvestigation({ missionId, investigationId: row.investigation_id });
        if (answer) onSelect(answer, row.saved_at);
        else setError(true);
      } else {
        const saved = await savedInvestigations(missionId);
        setItems(saved);
        setError(!saved);
      }
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return <section className="space-y-3 border-b border-line pb-4">
    <button type="button" className="text-sm font-medium underline" disabled={busy} onClick={() => load()}>
      {busy ? "Loading..." : "Load saved investigations"}
    </button>
    {error && <p role="alert">History unavailable or expired. Refresh the list and try again.</p>}
    {items?.length === 0 && <p>No saved results for this mission.</p>}
    {items?.map(row => <button type="button" key={row.investigation_id} disabled={busy}
      className="block w-full rounded-lg border border-line p-3 text-left text-sm" onClick={() => load(row)}>
      <span className="block text-xs text-ink-3">{row.status} / Expires {new Date(row.expires_at * 1000).toLocaleString()}</span>
      {row.question}
    </button>)}
  </section>;
}

function Opening({
  mission,
  capability,
  onPick,
}: {
  mission: DeskMission | undefined;
  capability: DeskCapability;
  onPick: (question: string) => void;
}) {
  return (
    <div className="panel relative overflow-hidden px-6 py-7 md:px-8">
      <span aria-hidden="true" className="pointer-events-none absolute inset-0 bg-[radial-gradient(55%_90%_at_0%_0%,rgb(176_146_95/0.07),transparent_65%)]" />
      <div className="relative">
        <p className="eyebrow">Ready to investigate</p>
        <p className="mt-3 text-xl font-semibold tracking-tight text-ink md:text-2xl">{mission?.name ?? "No mission"}</p>
        <p className="mt-1 font-mono text-xs text-ink-3">
          {mission?.id} · {mission?.frames ?? 0} frames · {mission?.incidents.length ?? 0} stored incidents
        </p>
        <p className="mt-5 max-w-2xl text-sm leading-relaxed text-ink-2">
          The model may call {capability.tools.length ? capability.tools.length : "the API's"} read-only tools
          {capability.maxRounds ? ` over at most ${capability.maxRounds} rounds` : ""}. AEGIS runs every call, checks every cited ID against what the
          tools returned and removes any it cannot verify. Findings are interpretation; the evidence behind them is stored fact.
        </p>
        {capability.tools.length ? (
          <p className="mt-3 flex flex-wrap gap-1.5">
            {capability.tools.map((t) => (
              <span key={t} className="rounded-[4px] border border-line px-1.5 py-0.5 text-[0.6875rem] text-ink-3">
                {toolWords(t)}
              </span>
            ))}
          </p>
        ) : null}
        <div className="mt-7">
          <p className="label mb-3">Starting points · the interface&apos;s questions, not the model&apos;s</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {STARTING_POINTS.map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => onPick(q)}
                className="rounded-[var(--radius-control)] border border-line px-4 py-3 text-left text-sm text-ink-2 transition-colors hover:border-accent/45 hover:bg-surface-2 hover:text-ink"
              >
                {q}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function Composer({
  ref,
  value,
  onChange,
  onSend,
  onQueue,
  workerRecent,
  submitting,
  disabled,
  pending,
  followUp,
  focus,
  onClearFocus,
  problem,
  reason,
}: {
  ref: React.Ref<HTMLTextAreaElement>;
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onQueue?: () => void;
  workerRecent: boolean;
  submitting: boolean;
  disabled: boolean;
  pending: boolean;
  followUp: boolean;
  focus: Focus;
  onClearFocus: () => void;
  problem: string | null;
  reason: string | null;
}) {
  const length = composeQuestion(value, focus).length;
  const over = length > MAX_QUESTION_CHARS;
  return (
    <form
      aria-label="Ask the analyst"
      className="glass z-10 rounded-[var(--radius-panel)] border border-line-strong p-3 shadow-[var(--shadow-float)] focus-within:border-accent/45 xl:sticky xl:bottom-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSend();
      }}
    >
      {focus ? (
        <div className="mb-2 flex items-center gap-2 px-1">
          <span className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-accent/35 bg-accent-wash py-0.5 pr-1 pl-2.5 text-[0.6875rem] text-accent-ink">
            <span className="truncate">Focus · {focus.id}</span>
            <button type="button" onClick={onClearFocus} aria-label="Remove the focus" className="rounded-full p-0.5 hover:bg-white/10">
              <X aria-hidden="true" className="size-3" />
            </button>
          </span>
        </div>
      ) : null}
      <label htmlFor="analyst-question" className="sr-only">
        {followUp ? "Follow-up question" : "Question"}
      </label>
      <textarea
        id="analyst-question"
        ref={ref}
        value={value}
        rows={2}
        maxLength={MAX_QUESTION_CHARS}
        disabled={submitting || (disabled && !pending)}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            onSend();
          }
        }}
        placeholder={
          reason ? "Questions cannot be sent from this desk." : followUp ? "Ask a follow-up about this mission…" : "Ask about this mission…"
        }
        className="block max-h-56 min-h-[3.25rem] w-full resize-none bg-transparent px-2 py-1.5 text-[0.9375rem] leading-relaxed text-ink [field-sizing:content] placeholder:text-ink-4 focus-visible:outline-none disabled:opacity-60"
      />
      {onQueue && !workerRecent && <p className="px-1 text-xs text-attention">
        No recent worker signal at page load. Background jobs may wait until their deadline.
      </p>}
      <div className="mt-2 flex flex-wrap items-center gap-3 px-1">
        <span className={cn("font-mono text-[0.6875rem]", over ? "text-danger" : "text-ink-4")}>
          {length}/{MAX_QUESTION_CHARS}
        </span>
        <span className="hidden text-[0.6875rem] text-ink-4 sm:inline">Ctrl + Enter to send</span>
        {problem ? (
          <span role="alert" className="text-xs text-attention">
            {problem}
          </span>
        ) : null}
        {onQueue && <button type="button" onClick={onQueue}
          disabled={disabled || !value.trim() || over} className="btn btn-secondary ml-auto h-9">
          {submitting ? "Submitting…" : "Run in background"}
        </button>}
        <button type="submit" className={cn("btn btn-primary h-9", !onQueue && "ml-auto")} disabled={disabled || !value.trim() || over}>
          {pending && !submitting ? "Investigating…" : followUp ? "Ask follow-up" : "Investigate"}
          <ArrowUp aria-hidden="true" className="size-4" />
        </button>
      </div>
    </form>
  );
}

function InvestigationHistory({
  threads,
  missions,
  activeKey,
  onOpen,
}: {
  threads: Thread[];
  missions: DeskMission[];
  activeKey: string;
  onOpen: (thread: Thread) => void;
}) {
  const used = threads.filter((t) => t.turns.length).reverse();
  if (!used.length) return <p className="text-sm text-ink-3">No question has been asked in this tab yet.</p>;
  return (
    <ul className="flex flex-col gap-2">
      {used.map((t) => {
        const name = missions.find((m) => m.id === t.missionId)?.name ?? t.missionId;
        const answered = t.turns.filter((turn) => turn.state === "answered").length;
        return (
          <li key={t.key}>
            <button
              type="button"
              onClick={() => onOpen(t)}
              aria-current={t.key === activeKey ? "true" : undefined}
              className={cn(
                "w-full rounded-[var(--radius-panel)] border px-4 py-3 text-left transition-colors hover:border-accent/45 hover:bg-surface-2",
                t.key === activeKey ? "border-accent/40 bg-surface-2" : "border-line",
              )}
            >
              <p className="line-clamp-2 text-sm text-ink">{t.turns[0]?.question}</p>
              <p className="mt-1 font-mono text-[0.6875rem] text-ink-3">
                {t.missionId} · {name}
              </p>
              <p className="mt-0.5 text-[0.6875rem] text-ink-4">
                {t.turns.length} question(s) · {answered} answered
                {t.key === activeKey ? " · open now" : ""}
              </p>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
