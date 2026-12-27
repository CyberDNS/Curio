import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { BrushCleaning, RefreshCw, ShieldCheck, UserPlus, Users } from "lucide-react";
import {
  deleteUser,
  getAdminUsers,
  getSignupMode,
  runInstanceAction,
  setSignupMode,
  setUserState,
} from "../../services/api";
import type { AdminUser, SignupMode } from "../../types";
import { parseServerDate, timeAgo } from "../../utils/serverTime";

const STATE_LABELS: Record<AdminUser["state"], string> = {
  active: "Active",
  pending: "Waiting for approval",
  deactivated: "Deactivated",
};

const STATE_STYLES: Record<AdminUser["state"], string> = {
  active: "border-green-700 text-green-800",
  pending: "border-amber-600 text-amber-800 bg-amber-50",
  deactivated: "border-newspaper-500 text-newspaper-600 bg-newspaper-100",
};

const SIGNUP_OPTIONS: { mode: SignupMode; label: string; hint: string }[] = [
  {
    mode: "open",
    label: "Everyone the login provider accepts",
    hint: "A new person gets an account at their first sign-in.",
  },
  {
    mode: "approval",
    label: "Only users I approve",
    hint: "A new person waits until an administrator approves them.",
  },
];

/** The detail of an API error, for the messages on this tab */
function errorText(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  if (typeof detail === "string") return detail;
  return error instanceof Error ? error.message : "Something went wrong";
}

const displayName = (user: AdminUser) => user.name || user.email;

function UserCard({
  user,
  busy,
  onAction,
}: {
  user: AdminUser;
  busy: boolean;
  onAction: (user: AdminUser, action: Action) => void;
}) {
  const actions: { action: Action; label: string; danger?: boolean }[] = [];
  if (!user.is_admin && !user.is_me) {
    if (user.state === "pending") {
      actions.push({ action: "approve", label: "Approve" });
      actions.push({ action: "reject", label: "Reject", danger: true });
    } else if (user.state === "active") {
      actions.push({ action: "deactivate", label: "Deactivate" });
      actions.push({ action: "delete", label: "Delete", danger: true });
    } else {
      actions.push({ action: "reactivate", label: "Reactivate" });
      actions.push({ action: "delete", label: "Delete", danger: true });
    }
  }

  return (
    <li className="border border-newspaper-300 bg-white p-4" aria-label={displayName(user)}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <div className="min-w-0">
          <p className="font-serif font-bold text-lg text-newspaper-900 break-words">
            {displayName(user)}
            {user.is_me && (
              <span className="ml-2 text-sm font-sans font-normal text-newspaper-600">
                (you)
              </span>
            )}
          </p>
          {user.name && (
            <p className="text-sm text-newspaper-600 break-all">{user.email}</p>
          )}
        </div>
        <div className="flex flex-wrap gap-2 text-xs font-semibold uppercase tracking-wide">
          {user.is_admin && (
            <span className="inline-flex items-center gap-1 border border-newspaper-900 bg-newspaper-900 text-white px-2 py-0.5">
              <ShieldCheck className="w-3 h-3" aria-hidden="true" />
              Administrator
            </span>
          )}
          <span className={`border px-2 py-0.5 ${STATE_STYLES[user.state]}`}>
            {STATE_LABELS[user.state]}
          </span>
        </div>
      </div>

      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 text-sm text-newspaper-700">
        <dt className="text-newspaper-500">Joined</dt>
        <dd>
          {user.created_at ? format(parseServerDate(user.created_at), "d MMM yyyy") : "–"}
        </dd>
        <dt className="text-newspaper-500">Last sign-in</dt>
        <dd>{user.last_login ? timeAgo(user.last_login) : "Never"}</dd>
      </dl>

      {actions.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {actions.map(({ action, label, danger }) => (
            <button
              key={action}
              type="button"
              disabled={busy}
              onClick={() => onAction(user, action)}
              className={`px-3 py-1.5 text-sm font-semibold border transition-colors disabled:opacity-50 ${
                danger
                  ? "border-red-700 text-red-700 hover:bg-red-700 hover:text-white"
                  : "border-newspaper-900 text-newspaper-900 hover:bg-newspaper-900 hover:text-white"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {user.is_admin && !user.is_me && (
        <p className="mt-3 text-xs text-newspaper-500">
          Administrators are set by the server.
        </p>
      )}
    </li>
  );
}

type Action = "approve" | "reject" | "deactivate" | "reactivate" | "delete";

function confirmText(user: AdminUser, action: Action): string | null {
  const who = user.name ? `${user.name} (${user.email})` : user.email;
  if (action === "delete") {
    return (
      `Delete ${who} and all their data: feeds, categories, articles, ` +
      `saved articles, tags, newspapers and settings? This cannot be undone.`
    );
  }
  if (action === "reject") {
    return `Reject the sign-up of ${who}? Their account is deleted.`;
  }
  if (action === "deactivate") {
    return `Deactivate ${who}? They lose access at once, also in open windows.`;
  }
  return null;
}

export default function UserSettings() {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(
    null
  );
  const [actionResult, setActionResult] = useState<{
    text: string;
    error?: boolean;
  } | null>(null);

  const { data: users = [], isLoading } = useQuery({
    queryKey: ["admin", "users"],
    queryFn: getAdminUsers,
  });
  const { data: signupMode } = useQuery({
    queryKey: ["admin", "signup"],
    queryFn: getSignupMode,
  });

  const userAction = useMutation({
    mutationFn: async ({ user, action }: { user: AdminUser; action: Action }) => {
      if (action === "delete" || action === "reject") {
        await deleteUser(user.id);
        return action === "reject"
          ? `Rejected ${displayName(user)}.`
          : `Deleted ${displayName(user)} and all their data.`;
      }
      await setUserState(user.id, action);
      const done = {
        approve: "Approved",
        deactivate: "Deactivated",
        reactivate: "Reactivated",
      }[action];
      return `${done} ${displayName(user)}.`;
    },
    onSuccess: (text) => setMessage({ text }),
    onError: (error) => setMessage({ text: errorText(error), error: true }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["admin", "users"] }),
  });

  const signup = useMutation({
    mutationFn: setSignupMode,
    onSuccess: (mode) => queryClient.setQueryData(["admin", "signup"], mode),
    onError: (error) => setMessage({ text: errorText(error), error: true }),
  });

  const instanceAction = useMutation({
    mutationFn: runInstanceAction,
    onMutate: () => setActionResult(null),
    onSuccess: (result) => setActionResult({ text: result.message }),
    onError: (error) => setActionResult({ text: errorText(error), error: true }),
  });

  const handleAction = (user: AdminUser, action: Action) => {
    const question = confirmText(user, action);
    if (question && !window.confirm(question)) return;
    setMessage(null);
    userAction.mutate({ user, action });
  };

  const waiting = users.filter((u) => u.state === "pending").length;

  return (
    <div className="space-y-8">
      <div>
        <h2 className="newspaper-heading text-2xl mb-2">Users</h2>
        <p className="text-sm text-newspaper-600">
          Who uses this Curio, who may sign up, and actions for the whole instance
        </p>
      </div>

      <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
        <div className="flex items-center gap-2 mb-3">
          <UserPlus className="w-5 h-5" aria-hidden="true" />
          <h3 className="font-semibold text-lg">Who may sign up</h3>
        </div>
        <fieldset className="space-y-3">
          <legend className="sr-only">Who may sign up</legend>
          {SIGNUP_OPTIONS.map((option) => (
            <label key={option.mode} className="flex items-start gap-3 cursor-pointer">
              <input
                type="radio"
                name="signup-mode"
                className="mt-1"
                checked={signupMode === option.mode}
                disabled={signupMode === undefined || signup.isPending}
                onChange={() => signup.mutate(option.mode)}
              />
              <span>
                <span className="block font-medium">{option.label}</span>
                <span className="block text-sm text-newspaper-600">{option.hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
      </section>

      <section>
        <div className="flex items-center gap-2 mb-3">
          <Users className="w-5 h-5" aria-hidden="true" />
          <h3 className="font-semibold text-lg">
            {users.length === 1 ? "1 user" : `${users.length} users`}
            {waiting > 0 && (
              <span className="ml-2 text-sm font-normal text-amber-800">
                · {waiting} waiting for approval
              </span>
            )}
          </h3>
        </div>
        {message && (
          <p
            role={message.error ? "alert" : "status"}
            className={`mb-3 px-4 py-2 text-sm border ${
              message.error
                ? "border-red-300 bg-red-50 text-red-800"
                : "border-newspaper-300 bg-newspaper-50 text-newspaper-800"
            }`}
          >
            {message.text}
          </p>
        )}
        {isLoading ? (
          <p className="text-newspaper-600">Loading users…</p>
        ) : (
          <ul className="space-y-3">
            {users.map((user) => (
              <UserCard
                key={user.id}
                user={user}
                busy={userAction.isPending}
                onAction={handleAction}
              />
            ))}
          </ul>
        )}
      </section>

      <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
        <h3 className="font-semibold text-lg mb-1">Actions for the whole instance</h3>
        <p className="text-sm text-newspaper-600 mb-4">
          These run for all users, like the scheduled update does.
        </p>
        <div className="flex flex-col sm:flex-row gap-2">
          <button
            type="button"
            disabled={instanceAction.isPending}
            onClick={() => instanceAction.mutate("cleanup")}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 border border-newspaper-900 font-semibold hover:bg-newspaper-900 hover:text-white transition-colors disabled:opacity-50"
          >
            <BrushCleaning className="w-4 h-4" aria-hidden="true" />
            Clean up old articles and images now
          </button>
          <button
            type="button"
            disabled={instanceAction.isPending}
            onClick={() => instanceAction.mutate("fetch-all")}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 border border-newspaper-900 font-semibold hover:bg-newspaper-900 hover:text-white transition-colors disabled:opacity-50"
          >
            <RefreshCw
              className={`w-4 h-4 ${instanceAction.isPending ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            Fetch and process all feeds now
          </button>
        </div>
        {instanceAction.isPending && (
          <p className="mt-3 text-sm text-newspaper-600" role="status">
            Working…
          </p>
        )}
        {actionResult && (
          <p
            role={actionResult.error ? "alert" : "status"}
            className={`mt-3 px-4 py-2 text-sm border ${
              actionResult.error
                ? "border-red-300 bg-red-50 text-red-800"
                : "border-green-300 bg-green-50 text-green-900"
            }`}
          >
            {actionResult.text}
          </p>
        )}
      </section>
    </div>
  );
}
