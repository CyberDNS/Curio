import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Loader2, Mail, RefreshCw, Trash2 } from "lucide-react";
import {
  approveWaitingEmail,
  deleteFeed,
  discardWaitingEmail,
  getNewsletterAddress,
  getNewsletters,
  getWaitingEmails,
  renewNewsletterAddress,
  updateNewsletter,
} from "../../services/api";
import type { Newsletter, NewsletterMode, WaitingEmail } from "../../types";
import { openReading } from "../../utils/readingView";
import { parseServerDate, timeAgo } from "../../utils/serverTime";

const MODES: { value: NewsletterMode; label: string }[] = [
  { value: "auto", label: "Automatic" },
  { value: "single", label: "Always one article" },
  { value: "links", label: "Always separate links" },
];

const buttonClass =
  "inline-flex items-center gap-1 px-3 py-1 text-xs border border-newspaper-300 hover:bg-newspaper-100 transition-colors disabled:opacity-50";

function Address() {
  const queryClient = useQueryClient();
  const [copied, setCopied] = useState(false);
  const { data: address } = useQuery({
    queryKey: ["newsletter-address"],
    queryFn: getNewsletterAddress,
  });
  const renew = useMutation({
    mutationFn: renewNewsletterAddress,
    onSuccess: (next) =>
      queryClient.setQueryData(["newsletter-address"], next),
  });

  const copy = async () => {
    if (!address) return;
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // The address stays visible to copy by hand
    }
  };

  return (
    <div className="p-4 border border-newspaper-300 bg-white space-y-2">
      <h4 className="font-semibold">Your newsletter address</h4>
      <p className="text-sm text-newspaper-600">
        Subscribe to a newsletter with this address; its issues then appear in
        your newspaper like any other article. Keep it to yourself.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <code className="px-2 py-1 bg-newspaper-100 text-sm break-all">
          {address ?? "…"}
        </code>
        <button
          type="button"
          onClick={copy}
          disabled={!address}
          className={buttonClass}
        >
          {copied ? (
            <Check className="w-3 h-3" />
          ) : (
            <Copy className="w-3 h-3" />
          )}
          {copied ? "Copied" : "Copy"}
        </button>
        <button
          type="button"
          onClick={() => {
            if (
              confirm(
                "Switch to a new address? Newsletters sent to the old address will no longer arrive, so you would have to subscribe again with the new one."
              )
            ) {
              renew.mutate();
            }
          }}
          disabled={renew.isPending}
          className={buttonClass}
        >
          <RefreshCw className="w-3 h-3" />
          New address
        </button>
      </div>
    </div>
  );
}

function WaitingList() {
  const queryClient = useQueryClient();
  const { data: waiting = [] } = useQuery({
    queryKey: ["newsletter-waiting"],
    queryFn: getWaitingEmails,
    refetchInterval: 60000,
  });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["newsletter-waiting"] });
    queryClient.invalidateQueries({ queryKey: ["newsletters"] });
  };
  const approve = useMutation({
    mutationFn: approveWaitingEmail,
    onSuccess: refresh,
  });
  const discard = useMutation({
    mutationFn: discardWaitingEmail,
    onSuccess: refresh,
  });

  return (
    <div className="space-y-2">
      <h4 className="font-semibold">Waiting</h4>
      {waiting.length === 0 ? (
        <p className="text-sm text-newspaper-600">
          No emails from new senders. When you subscribe somewhere, the
          confirmation email appears here.
        </p>
      ) : (
        <>
          <p className="text-sm text-newspaper-600">
            Emails from senders you have not approved yet. Read one to confirm
            a subscription; approve the sender to get its issues in your
            newspaper. Emails nobody approves are deleted after 14 days.
          </p>
          <ul className="space-y-2">
            {waiting.map((email: WaitingEmail) => (
              <li
                key={email.id}
                className="p-3 border border-newspaper-300 bg-white flex flex-wrap items-center justify-between gap-2"
              >
                <div className="min-w-0 break-words">
                  <p className="font-semibold text-sm">
                    {email.subject || "(no subject)"}
                  </p>
                  <p className="text-xs text-newspaper-600">
                    {email.sender_name
                      ? `${email.sender_name} <${email.sender}>`
                      : email.sender}
                    {" · "}
                    {parseServerDate(
                      email.sent_at ?? email.received_at
                    ).toLocaleString()}
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      openReading({ kind: "waiting", id: email.id })
                    }
                    className={buttonClass}
                  >
                    <Mail className="w-3 h-3" />
                    Read
                  </button>
                  <button
                    type="button"
                    onClick={() => approve.mutate(email.id)}
                    disabled={approve.isPending}
                    className="inline-flex items-center gap-1 px-3 py-1 text-xs bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
                  >
                    <Check className="w-3 h-3" />
                    Approve sender
                  </button>
                  <button
                    type="button"
                    onClick={() => discard.mutate(email.id)}
                    disabled={discard.isPending}
                    className={`${buttonClass} text-red-700`}
                  >
                    <Trash2 className="w-3 h-3" />
                    Discard
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function Unsubscribe({ link }: { link: string | null }) {
  if (!link) {
    return (
      <p className="text-xs text-newspaper-600">
        To unsubscribe for good, use the unsubscribe link at the end of one of
        its emails. Stopping it here only keeps its emails out of Curio.
      </p>
    );
  }
  const isMail = link.toLowerCase().startsWith("mailto:");
  return (
    <p className="text-xs text-newspaper-600">
      To unsubscribe for good,{" "}
      <a
        href={link}
        target="_blank"
        rel="noopener noreferrer"
        className="underline font-semibold"
      >
        {isMail ? "send the sender's unsubscribe email" : "open the sender's unsubscribe page"}
      </a>
      {isMail
        ? " from the mailbox you subscribed with, or ask the sender"
        : ""}
      . Stopping it here only keeps its emails out of Curio.
    </p>
  );
}

function NewsletterRow({ newsletter }: { newsletter: Newsletter }) {
  const queryClient = useQueryClient();
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: ["newsletters"] });
  const update = useMutation({
    mutationFn: (change: { mode?: NewsletterMode; is_active?: boolean }) =>
      updateNewsletter(newsletter.id, change),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: () => deleteFeed(newsletter.id),
    onSuccess: refresh,
  });

  return (
    <li
      className={`p-3 border bg-white space-y-2 ${
        newsletter.is_active ? "border-newspaper-300" : "border-newspaper-200 opacity-75"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 break-words">
          <p className="font-semibold">
            {newsletter.name}
            {!newsletter.is_active && (
              <span className="ml-2 px-1.5 py-0.5 text-[10px] uppercase tracking-wide bg-newspaper-200 text-newspaper-800">
                Stopped
              </span>
            )}
          </p>
          <p className="text-xs text-newspaper-600">
            {newsletter.sender}
            {newsletter.last_issue_at &&
              ` · last issue ${timeAgo(newsletter.last_issue_at)}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs flex items-center gap-1">
            <span>Issues as</span>
            <select
              aria-label={`Issues of ${newsletter.name}`}
              value={newsletter.mode}
              onChange={(e) =>
                update.mutate({ mode: e.target.value as NewsletterMode })
              }
              className="border border-newspaper-300 px-1 py-0.5 text-xs"
            >
              {MODES.map((mode) => (
                <option key={mode.value} value={mode.value}>
                  {mode.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            onClick={() => update.mutate({ is_active: !newsletter.is_active })}
            disabled={update.isPending}
            className={buttonClass}
          >
            {newsletter.is_active ? "Stop" : "Resume"}
          </button>
          <button
            type="button"
            onClick={() => {
              if (
                confirm(
                  `Remove "${newsletter.name}"? Its next email waits for your approval again.`
                )
              ) {
                remove.mutate();
              }
            }}
            disabled={remove.isPending}
            className="p-1 text-red-600 hover:bg-red-50"
            title="Remove newsletter"
            aria-label={`Remove ${newsletter.name}`}
          >
            <Trash2 className="w-4 h-4" />
          </button>
        </div>
      </div>
      <Unsubscribe link={newsletter.unsubscribe_url} />
    </li>
  );
}

function NewsletterList() {
  const { data: newsletters = [], isLoading } = useQuery({
    queryKey: ["newsletters"],
    queryFn: getNewsletters,
  });
  if (isLoading) return <Loader2 className="w-5 h-5 animate-spin" />;
  return (
    <div className="space-y-2">
      <h4 className="font-semibold">Your newsletters</h4>
      {newsletters.length === 0 ? (
        <p className="text-sm text-newspaper-600">
          None yet. Approve a sender under &quot;Waiting&quot; to add one.
        </p>
      ) : (
        <ul className="space-y-2">
          {newsletters.map((newsletter) => (
            <NewsletterRow key={newsletter.id} newsletter={newsletter} />
          ))}
        </ul>
      )}
    </div>
  );
}

/** The reader's newsletters, below their feeds; only when the server has a mailbox. */
export default function NewsletterSettings() {
  return (
    <section className="space-y-4" aria-labelledby="newsletters-heading">
      <h2 id="newsletters-heading" className="newspaper-heading text-2xl">
        Newsletters
      </h2>
      <Address />
      <WaitingList />
      <NewsletterList />
    </section>
  );
}
