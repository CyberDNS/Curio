import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import {
  BrushCleaning,
  Gauge,
  RefreshCw,
  ShieldCheck,
  UserPlus,
  Users,
} from "lucide-react";
import {
  deleteUser,
  getAdminUsers,
  getDefaultAILimit,
  getSignupMode,
  runInstanceAction,
  setDefaultAILimit,
  setSignupMode,
  setUserAILimit,
  setUserState,
} from "../../services/api";
import type { AdminUser, SignupMode, UserAILimit } from "../../types";
import { articleCount, formatTokens } from "../../utils/aiUsage";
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

/** A positive whole number typed into a field, or null */
function parseLimit(text: string): number | null {
  const n = Number(text);
  return text.trim() !== "" && Number.isInteger(n) && n > 0 ? n : null;
}

function limitLabel(limit: AdminUser["ai_limit"]): string {
  if (limit.mode === "none") return "No limit";
  if (limit.mode === "own") return `${articleCount(limit.value ?? 0)} a day`;
  return limit.effective === null
    ? "Default (no limit)"
    : `Default (${articleCount(limit.effective)} a day)`;
}

/** The default daily AI limit of every user */
function DefaultLimitForm({
  limit,
  saving,
  onSave,
}: {
  limit: number | null;
  saving: boolean;
  onSave: (limit: number | null) => void;
}) {
  const [limited, setLimited] = useState(limit !== null);
  const [text, setText] = useState(limit === null ? "" : String(limit));
  const value = limited ? parseLimit(text) : null;
  const valid = !limited || value !== null;
  const changed = value !== limit;

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (valid && changed) onSave(value);
      }}
      className="space-y-3"
    >
      <fieldset className="space-y-3">
        <legend className="sr-only">Default daily AI limit</legend>
        <label className="flex items-start gap-3 cursor-pointer">
          <input
            type="radio"
            name="default-ai-limit"
            className="mt-1"
            checked={!limited}
            onChange={() => setLimited(false)}
          />
          <span className="font-medium">No limit</span>
        </label>
        <div className="flex items-center flex-wrap gap-x-3 gap-y-1">
          <label className="flex items-center gap-3 cursor-pointer">
            <input
              type="radio"
              name="default-ai-limit"
              checked={limited}
              onChange={() => setLimited(true)}
            />
            <span className="font-medium">At most</span>
          </label>
          <input
            type="number"
            min={1}
            inputMode="numeric"
            aria-label="Articles per user and day"
            value={text}
            onFocus={() => setLimited(true)}
            onChange={(e) => {
              setLimited(true);
              setText(e.target.value);
            }}
            className="w-24 px-2 py-1 border border-newspaper-300 focus:outline-hidden focus:border-newspaper-900"
          />
          <span className="font-medium" aria-hidden="true">
            articles per user and day
          </span>
        </div>
      </fieldset>
      <button
        type="submit"
        disabled={!valid || !changed || saving}
        className="px-3 py-1.5 text-sm font-semibold border border-newspaper-900 text-newspaper-900 hover:bg-newspaper-900 hover:text-white transition-colors disabled:opacity-50"
      >
        Save limit
      </button>
    </form>
  );
}

/** Usage of one user, and their limit with a small row to change it */
function AIUsageLine({
  user,
  saving,
  onSave,
}: {
  user: AdminUser;
  saving: boolean;
  onSave: (user: AdminUser, limit: UserAILimit) => Promise<boolean>;
}) {
  const [editing, setEditing] = useState(false);
  const [mode, setMode] = useState<UserAILimit["mode"]>(user.ai_limit.mode);
  const [text, setText] = useState(
    user.ai_limit.value === null ? "" : String(user.ai_limit.value)
  );
  const usage = user.ai_usage;
  const value = mode === "own" ? parseLimit(text) : null;
  const valid = mode !== "own" || value !== null;

  const open = () => {
    setMode(user.ai_limit.mode);
    setText(user.ai_limit.value === null ? "" : String(user.ai_limit.value));
    setEditing(true);
  };

  return (
    <>
      <dt className="text-newspaper-500">AI today</dt>
      <dd>
        {articleCount(usage.articles_today)} · {formatTokens(usage.tokens_today)} tokens
      </dd>
      <dt className="text-newspaper-500">AI 30 days</dt>
      <dd>
        {articleCount(usage.articles_30_days)} ·{" "}
        {formatTokens(usage.tokens_30_days)} tokens
      </dd>
      <dt className="text-newspaper-500">Daily limit</dt>
      <dd className="flex flex-wrap items-baseline gap-x-2">
        <span>{limitLabel(user.ai_limit)}</span>
        {!editing && (
          <button
            type="button"
            onClick={open}
            aria-label={`Change the daily AI limit of ${displayName(user)}`}
            className="text-sm underline text-newspaper-700 hover:text-newspaper-900"
          >
            Change
          </button>
        )}
      </dd>
      {editing && (
        <dd className="col-span-2 mt-2">
          <form
            className="flex flex-wrap items-center gap-2 border border-newspaper-200 bg-newspaper-50 p-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (!valid) return;
              onSave(user, { mode, value }).then((saved) => saved && setEditing(false));
            }}
          >
            <select
              aria-label={`Daily AI limit of ${displayName(user)}`}
              value={mode}
              onChange={(e) => setMode(e.target.value as UserAILimit["mode"])}
              className="px-2 py-1 border border-newspaper-300 bg-white"
            >
              <option value="default">Use the default</option>
              <option value="none">No limit</option>
              <option value="own">Own number</option>
            </select>
            {mode === "own" && (
              <label className="flex items-center gap-2">
                <input
                  type="number"
                  min={1}
                  inputMode="numeric"
                  aria-label="Articles per day"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  className="w-20 px-2 py-1 border border-newspaper-300 bg-white"
                />
                <span>a day</span>
              </label>
            )}
            <button
              type="submit"
              disabled={!valid || saving}
              className="px-3 py-1 text-sm font-semibold border border-newspaper-900 bg-newspaper-900 text-white disabled:opacity-50"
            >
              Save
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="px-3 py-1 text-sm border border-newspaper-300 bg-white"
            >
              Cancel
            </button>
          </form>
        </dd>
      )}
    </>
  );
}

function UserCard({
  user,
  busy,
  onAction,
  savingLimit,
  onSaveLimit,
}: {
  user: AdminUser;
  busy: boolean;
  onAction: (user: AdminUser, action: Action) => void;
  savingLimit: boolean;
  onSaveLimit: (user: AdminUser, limit: UserAILimit) => Promise<boolean>;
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
        <AIUsageLine user={user} saving={savingLimit} onSave={onSaveLimit} />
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

interface UserSettingsProps {
  /** One reader without sign-in: no user list, sign-up or per-user limits */
  singleUser?: boolean;
}

function SingleUserNote() {
  return (
    <section
      aria-label="Single-user mode"
      className="border border-newspaper-300 p-4 sm:p-6 bg-newspaper-50"
    >
      <div className="flex items-center gap-2 mb-1">
        <ShieldCheck className="w-5 h-5" aria-hidden="true" />
        <h3 className="font-semibold text-lg">Single-user mode</h3>
      </div>
      <p className="text-sm text-newspaper-700">
        This Curio has one reader and no sign-in. Everybody who can reach its
        address can read and change everything here, including your personal
        feed addresses and settings, and can cause AI costs. That is fine in
        your home network or behind a proxy with its own sign-in, not directly
        on the internet.
      </p>
      <p className="text-sm text-newspaper-600 mt-2">
        For several readers, configure a login provider; the first
        administrator to sign in then keeps this newspaper.
      </p>
    </section>
  );
}

export default function UserSettings({ singleUser = false }: UserSettingsProps) {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(
    null
  );
  const [limitMessage, setLimitMessage] = useState<{
    text: string;
    error?: boolean;
  } | null>(null);
  const [actionResult, setActionResult] = useState<{
    text: string;
    error?: boolean;
  } | null>(null);

  const { data: users = [], isLoading } = useQuery({
    queryKey: ["admin", "users"],
    queryFn: getAdminUsers,
    enabled: !singleUser,
  });
  const { data: signupMode } = useQuery({
    queryKey: ["admin", "signup"],
    queryFn: getSignupMode,
    enabled: !singleUser,
  });
  const { data: defaultLimit } = useQuery({
    queryKey: ["admin", "ai-limit"],
    queryFn: getDefaultAILimit,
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

  const defaultLimitChange = useMutation({
    mutationFn: setDefaultAILimit,
    onSuccess: (limit) => {
      queryClient.setQueryData(["admin", "ai-limit"], limit);
      setLimitMessage({
        text:
          limit === null
            ? "Saved: no daily AI limit."
            : `Saved: at most ${articleCount(limit)} per user and day.`,
      });
    },
    onError: (error) => setLimitMessage({ text: errorText(error), error: true }),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
      // The administrator's own limit may have changed
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });

  const userLimit = useMutation({
    mutationFn: ({ user, limit }: { user: AdminUser; limit: UserAILimit }) =>
      setUserAILimit(user.id, limit),
    onSuccess: (user) =>
      setMessage({
        text: `Daily AI limit of ${displayName(user)}: ${limitLabel(user.ai_limit).toLowerCase()}.`,
      }),
    onError: (error) => setMessage({ text: errorText(error), error: true }),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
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
          {singleUser
            ? "How much AI this Curio may use, and actions for the whole instance"
            : "Who uses this Curio, who may sign up, how much AI each user may use, and actions for the whole instance"}
        </p>
      </div>

      {singleUser && <SingleUserNote />}

      {!singleUser && (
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
      )}

      <section className="border border-newspaper-300 p-4 sm:p-6 bg-white">
        <div className="flex items-center gap-2 mb-1">
          <Gauge className="w-5 h-5" aria-hidden="true" />
          <h3 className="font-semibold text-lg">Daily AI limit</h3>
        </div>
        <p className="text-sm text-newspaper-600 mb-3">
          How many articles the AI rates per user and day (UTC). Articles over
          the limit wait for the next day.
          {!singleUser && " Below, a user can get an exception."}
        </p>
        {defaultLimit !== undefined && (
          <DefaultLimitForm
            key={String(defaultLimit)}
            limit={defaultLimit}
            saving={defaultLimitChange.isPending}
            onSave={(limit) => {
              setLimitMessage(null);
              defaultLimitChange.mutate(limit);
            }}
          />
        )}
        {limitMessage && (
          <p
            role={limitMessage.error ? "alert" : "status"}
            className={`mt-3 px-4 py-2 text-sm border ${
              limitMessage.error
                ? "border-red-300 bg-red-50 text-red-800"
                : "border-newspaper-300 bg-newspaper-50 text-newspaper-800"
            }`}
          >
            {limitMessage.text}
          </p>
        )}
      </section>

      {!singleUser && (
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
                  savingLimit={userLimit.isPending}
                  onSaveLimit={(user, limit) => {
                    setMessage(null);
                    return userLimit.mutateAsync({ user, limit }).then(
                      () => true,
                      () => false
                    );
                  }}
                />
              ))}
            </ul>
          )}
        </section>
      )}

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
