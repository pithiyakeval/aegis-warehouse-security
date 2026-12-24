import { Workspace } from "@/components/motion";
import { WorkspaceHeader } from "@/components/ui/layout";
import { TextLink } from "@/components/ui/states";
import { workflowBySlug } from "@/lib/navigation";

const WHERE: Record<string, string> = {
  streamlit: "Still served by the Streamlit dashboard",
  planned: "Not built yet",
  available: "Available",
};

/**
 * A workspace that has not moved to this frontend yet. It says so plainly, with what the API already
 * provides and what is missing (from the Phase 0 report), rather than showing placeholder data.
 */
export function PendingWorkspace({ slug }: { slug: string }) {
  const w = workflowBySlug(slug);
  if (!w) return null;
  return (
    <Workspace>
      <WorkspaceHeader eyebrow={`${WHERE[w.availability]} · ${w.milestone}`} title={w.label} description={w.summary} />
      <div className="grid max-w-5xl gap-x-16 gap-y-10 border-t border-line pt-10 md:grid-cols-2">
        <section>
          <h2 className="eyebrow">The AEGIS API today</h2>
          <p className="mt-3 text-ink-2">{w.apiToday}</p>
        </section>
        <section>
          <h2 className="eyebrow">Before it moves here</h2>
          {w.gaps.length ? (
            <ul className="mt-3 space-y-2 text-ink-2">
              {w.gaps.map((gap) => (
                <li key={gap} className="flex gap-3">
                  <span aria-hidden="true" className="mt-2.5 size-1 shrink-0 rounded-full bg-ink-4" />
                  {gap}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-3 text-ink-2">No backend change is needed; the workspace is scheduled for {w.milestone}.</p>
          )}
        </section>
      </div>
      <p className="mt-14 max-w-3xl text-sm text-ink-3">
        Nothing on this page is sample or placeholder data. The migration plan and the API inventory are in{" "}
        <span className="font-mono text-ink-2">docs/NEXTJS_MIGRATION.md</span>. Incident investigation is available now in{" "}
        <TextLink href="/incidents">Incident Intelligence</TextLink>.
      </p>
    </Workspace>
  );
}
