import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Clock, Rss, Wrench } from "lucide-react";
import type { ReactNode } from "react";
import { getStatus } from "../../services/api";
import { useAuth } from "../../contexts/AuthContext";
import type { AIErrorKind, AppStatus, MailboxErrorKind } from "../../types";
import { durationSince } from "../../utils/serverTime";
import { localTimeAhead } from "../../utils/aiUsage";

/** Why articles may be missing; refreshed every minute, and more often while
 * new sources are being fetched, so the page learns soon that it is done. */
export function useAppStatus() {
  const { user } = useAuth();
  const { data } = useQuery({
    queryKey: ["status"],
    queryFn: getStatus,
    refetchInterval: (query) =>
      query.state.data?.fetching_new_sources ? 15000 : 60000,
    retry: false,
    enabled: !!user,
  });
  return data;
}

export const AI_PROBLEMS: Record<AIErrorKind, string> = {
  key_rejected: "The AI provider rejects the API key.",
  model_unavailable:
    "The AI model was not found. The provider may have retired it.",
  rate_limited:
    "The AI provider is rate limiting Curio, or the account has run out of credit.",
  unreachable: "The AI provider cannot be reached or is not working.",
  other: "The AI calls fail.",
};

function Notice({
  tone,
  icon,
  title,
  children,
  label,
}: {
  tone: "operator" | "reader";
  icon: ReactNode;
  title: string;
  children: ReactNode;
  label?: string;
}) {
  const style =
    tone === "operator"
      ? "bg-red-50 border-red-300 text-red-900"
      : "bg-yellow-50 border-yellow-200 text-yellow-900";
  return (
    <div
      className={`p-3 border rounded-lg flex items-start gap-3 text-sm ${style}`}
      role="status"
    >
      <span className="shrink-0 mt-0.5">{icon}</span>
      <div>
        <p className="font-semibold">
          {label && (
            <span className="mr-2 px-1.5 py-0.5 text-xs uppercase tracking-wide bg-red-700 text-white rounded-sm">
              {label}
            </span>
          )}
          {title}
        </p>
        <div className="mt-1">{children}</div>
      </div>
    </div>
  );
}

const MAILBOX_PROBLEMS: Record<MailboxErrorKind, string> = {
  login_refused: "The mail server refuses the user name or password.",
  unreachable: "The mail server cannot be reached.",
  folder_missing: "The mailbox folder was not found.",
  encryption_failed:
    "No encrypted connection to the mail server could be made (TLS failed or is not offered).",
  other: "Reading the mailbox fails.",
};

/** Problems of the shared services: details for operators, a short note for others. */
export function ServiceNotices({ status }: { status: AppStatus }) {
  const notices: ReactNode[] = [];
  const operator = status.operator;

  if (operator) {
    if (operator.ai.failing) {
      const kind = operator.ai.error_kind ?? "other";
      notices.push(
        <Notice
          key="ai"
          tone="operator"
          label="Operator"
          icon={<Wrench className="w-5 h-5" />}
          title={
            operator.ai.failing_since
              ? `Article rating has been failing for ${durationSince(operator.ai.failing_since)}`
              : "Article rating is failing"
          }
        >
          <p>{AI_PROBLEMS[kind]}</p>
          <p>
            New articles stay unrated until the API key, model or provider
            settings of this Curio installation are fixed. Curio retries
            automatically; the log has the details.
          </p>
        </Notice>
      );
    }
    if (operator.storage.data_unmapped) {
      notices.push(
        <Notice
          key="data-folder"
          tone="operator"
          label="Operator"
          icon={<Wrench className="w-5 h-5" />}
          title="The database will be lost with the next update"
        >
          <p>
            The data folder /app/data is not mapped to a folder of the server,
            so Curio's database is inside the container. Map /app/data to a
            folder on a local disk (not a network share) before the next
            update; the README explains how.
          </p>
        </Notice>
      );
    }
    if (operator.storage.full) {
      notices.push(
        <Notice
          key="storage"
          tone="operator"
          label="Operator"
          icon={<Wrench className="w-5 h-5" />}
          title={
            operator.storage.full_since
              ? `Image storage has been full for ${durationSince(operator.storage.full_since)}`
              : "Image storage is full"
          }
        >
          <p>
            New images are not stored; articles link to the original images
            instead. Raise the storage limit or free space.
          </p>
        </Notice>
      );
    }
    if (operator.mailbox?.failing) {
      const kind = operator.mailbox.error_kind ?? "other";
      notices.push(
        <Notice
          key="mailbox"
          tone="operator"
          label="Operator"
          icon={<Wrench className="w-5 h-5" />}
          title={
            operator.mailbox.failing_since
              ? `The newsletter mailbox has been failing for ${durationSince(operator.mailbox.failing_since)}`
              : "The newsletter mailbox is failing"
          }
        >
          <p>{MAILBOX_PROBLEMS[kind]}</p>
          <p>
            New newsletter emails stay in the mailbox until its settings in
            this Curio installation are fixed. Curio retries automatically; the
            log has the details.
          </p>
        </Notice>
      );
    }
  } else if (status.ratings_delayed) {
    notices.push(
      <Notice
        key="delayed"
        tone="reader"
        icon={<Clock className="w-5 h-5" />}
        title="Article ratings are delayed"
      >
        <p>
          The AI service that rates new articles is having problems. The
          operator has been informed; new articles appear once they are rated.
        </p>
      </Notice>
    );
  }

  if (notices.length === 0) return null;
  return <div className="space-y-2">{notices}</div>;
}

/** What the user can see or fix: waiting articles and failing feeds. */
export function ReaderHints({ status }: { status: AppStatus }) {
  const hints: ReactNode[] = [];

  if (status.waiting_articles > 0) {
    const n = status.waiting_articles;
    hints.push(
      <Notice
        key="waiting"
        tone="reader"
        icon={<Clock className="w-5 h-5" />}
        title={
          n === 1
            ? "1 article is waiting to be rated"
            : `${n} articles are waiting to be rated`
        }
      >
        {status.ai_usage?.limit_reached ? (
          <p>
            They wait because your daily AI limit is reached. Rating continues{" "}
            {localTimeAhead(status.ai_usage.resets_at)}.
          </p>
        ) : (
          <p>They appear in the newspaper once the AI has rated them.</p>
        )}
      </Notice>
    );
  }

  if (status.failing_feeds > 0) {
    const n = status.failing_feeds;
    hints.push(
      <Notice
        key="feeds"
        tone="reader"
        icon={<Rss className="w-5 h-5" />}
        title={n === 1 ? "1 feed is failing" : `${n} feeds are failing`}
      >
        <p>
          You can fix this in the{" "}
          <Link to="/settings" className="underline font-semibold">
            feed settings
          </Link>
          , which show why each feed fails.
        </p>
      </Notice>
    );
  }

  if (hints.length === 0) return null;
  return <div className="space-y-2">{hints}</div>;
}

/** Number of notices, for a compact indicator. */
export function countNotices(status: AppStatus): number {
  const operator = status.operator;
  return (
    (operator
      ? Number(operator.ai.failing) +
        Number(operator.storage.full) +
        Number(!!operator.storage.data_unmapped) +
        Number(!!operator.mailbox?.failing)
      : Number(status.ratings_delayed)) +
    Number(status.waiting_articles > 0) +
    Number(status.failing_feeds > 0)
  );
}
