"use client";

/** Unexpected failures only: expected API failures are rendered as designed states by each page. */
export default function ErrorBoundary({ error, retry }: { error: unknown; retry: () => void }) {
  const digest = error instanceof Error && "digest" in error ? String((error as { digest?: string }).digest ?? "") : "";
  return (
    <div role="alert" className="rounded-[var(--radius-panel)] border border-danger/30 bg-danger/[0.04] px-8 py-10">
      <p className="text-lg font-medium text-ink">This workspace failed to render.</p>
      <p className="mt-2 max-w-2xl text-sm text-ink-2">
        An unexpected error occurred. No data was changed. Try again; if it persists, report the reference below.
      </p>
      {digest ? <p className="mt-4 font-mono text-xs text-ink-3">reference {digest}</p> : null}
      <button
        type="button"
        onClick={() => retry()}
        className="btn btn-primary mt-6"
      >
        Try again
      </button>
    </div>
  );
}
