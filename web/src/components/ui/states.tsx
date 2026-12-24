import Link from "next/link";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";
import type { ApiFailure, ApiFailureKind } from "@/server/api/client";

/** Nothing to show, and why, and what the operator can do next. */
export function EmptyState({
  title,
  children,
  action,
  className,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("rounded-[var(--radius-panel)] border border-dashed border-line-strong px-8 py-12", className)}>
      <p className="text-lg font-medium text-ink">{title}</p>
      {children ? <div className="mt-2 max-w-2xl text-sm text-ink-2">{children}</div> : null}
      {action ? <div className="mt-6">{action}</div> : null}
    </div>
  );
}

const FAILURE_COPY: Record<ApiFailureKind, { title: string; next: string }> = {
  unconfigured: {
    title: "This frontend is not configured",
    next: "Set the server-side variables in web/.env.local (see web/README.md). Values are never shown here.",
  },
  unreachable: {
    title: "The AEGIS API cannot be reached",
    next: "Check that the API is running and that AEGIS_API_BASE_URL points at it. A free-plan host may be waking up; try again in a minute.",
  },
  unauthorized: {
    title: "The API refused this frontend's key",
    next: "AEGIS_API_READ_KEY does not match the API's read or operator key.",
  },
  forbidden: { title: "This key is not allowed to do that", next: "The operation needs a role this frontend does not hold." },
  not_found: { title: "Not found", next: "The record is not stored." },
  invalid_request: { title: "The API rejected the request", next: "The request was not valid for this record." },
  rate_limited: { title: "Too many requests", next: "The API is limiting this key. Wait, then try again." },
  unavailable: {
    title: "The AEGIS API is unavailable",
    next: "The API answered but its database or service is not available. Nothing is shown rather than stale data.",
  },
  server_error: { title: "The AEGIS API failed", next: "The error is recorded under the request ID below." },
  contract: {
    title: "Unexpected response from the API",
    next: "The response did not match the contract this frontend was built against, so it is not displayed.",
  },
};

/** A failed API read, explained with the API's own code and request ID (never a key or address). */
export function ApiFailureState({ failure, action }: { failure: ApiFailure; action?: ReactNode }) {
  const copy = FAILURE_COPY[failure.kind];
  return (
    <div role="alert" className="rounded-[var(--radius-panel)] border border-danger/30 bg-danger/[0.04] px-8 py-10">
      <p className="text-lg font-medium text-ink">{copy.title}</p>
      <p className="mt-2 max-w-2xl text-sm text-ink-2">{failure.message}</p>
      <p className="mt-1 max-w-2xl text-sm text-ink-3">{copy.next}</p>
      <dl className="mt-5 flex flex-wrap gap-x-6 gap-y-1 font-mono text-xs text-ink-3">
        {failure.status ? (
          <div>
            <dt className="inline">HTTP </dt>
            <dd className="inline text-ink-2">{failure.status}</dd>
          </div>
        ) : null}
        {failure.code ? (
          <div>
            <dt className="inline">code </dt>
            <dd className="inline text-ink-2">{failure.code}</dd>
          </div>
        ) : null}
        {failure.requestId ? (
          <div>
            <dt className="inline">request </dt>
            <dd className="inline text-ink-2">{failure.requestId}</dd>
          </div>
        ) : null}
        {failure.retryAfterSeconds ? (
          <div>
            <dt className="inline">retry after </dt>
            <dd className="inline text-ink-2">{failure.retryAfterSeconds} s</dd>
          </div>
        ) : null}
      </dl>
      {action ? <div className="mt-6">{action}</div> : null}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("skeleton h-4", className)} />;
}

export function TextLink({ href, children, className }: { href: string; children: ReactNode; className?: string }) {
  return (
    <Link
      href={href}
      className={cn(
        "text-accent-ink underline decoration-accent/30 underline-offset-4 transition-colors hover:text-accent-hover hover:decoration-accent",
        className,
      )}
    >
      {children}
    </Link>
  );
}
