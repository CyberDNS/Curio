import { useCallback, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { Check, Loader2, Plus } from "lucide-react";
import {
  createCategory,
  createFeed,
  createOrUpdateSetting,
  deleteCategory,
  deleteFeed,
  discoverSources,
  getCategories,
  getFeeds,
  getSetting,
  reopenFirstSteps,
  skipFirstSteps,
  startFirstNewspaper,
} from "../../services/api";
import { OfferItem } from "../Settings/AddSourceForm";
import FeedListImport from "../Settings/FeedListImport";
import { AI_PROBLEMS } from "../Articles/StatusNotices";
import { localTimeAhead } from "../../utils/aiUsage";
import type { DiscoverResult, FirstSteps as Steps, SourceOffer } from "../../types";

export const FIRST_STEPS_KEY = ["first-steps"];
const INTERESTS_KEY = ["settings", "llm_selection_prompt"];

/** How long typing pauses before the interests are saved */
const SAVE_AFTER_MS = 800;

/** The sections a new reader can tap; the description guides the AI */
export const SECTIONS = [
  { name: "Local", description: "News from the reader's own town and region" },
  { name: "World", description: "International news and world politics" },
  { name: "Science", description: "Research, discoveries, health and the environment" },
  { name: "Technology", description: "Computers, the internet, gadgets and the tech industry" },
  { name: "Business", description: "Economy, companies, markets and personal finance" },
  { name: "Culture", description: "Arts, books, film, music and society" },
  { name: "Sports", description: "Sports results, teams and athletes" },
].map((section) => ({ ...section, slug: section.name.toLowerCase() }));

const stepHeading = "font-serif text-xl font-bold text-newspaper-900";
const stepText = "text-sm text-newspaper-600 mt-1";
const link =
  "underline underline-offset-2 text-newspaper-700 hover:text-newspaper-900 cursor-pointer";

/** The reader's interests, saved while they type and when they leave the field */
function useInterests() {
  const queryClient = useQueryClient();
  const { data: saved, isFetched } = useQuery({
    queryKey: INTERESTS_KEY,
    queryFn: () => getSetting("llm_selection_prompt"),
    retry: false,
  });
  const [draft, setDraft] = useState<string | null>(null);
  const savedValue = saved?.value ?? "";
  const pending = useRef<string | null>(null);

  const save = useMutation({
    mutationFn: (value: string) =>
      createOrUpdateSetting({ key: "llm_selection_prompt", value }),
    onSuccess: (setting) => queryClient.setQueryData(INTERESTS_KEY, setting),
  });
  const { mutateAsync } = save;

  /** Saves what was typed and not saved yet; resolves when it is saved */
  const flush = useCallback(async () => {
    const value = pending.current;
    pending.current = null;
    if (value !== null && value !== savedValue) await mutateAsync(value);
  }, [mutateAsync, savedValue]);

  useEffect(() => {
    if (draft === null) return;
    pending.current = draft;
    const timer = setTimeout(() => void flush(), SAVE_AFTER_MS);
    return () => clearTimeout(timer);
  }, [draft, flush]);

  return {
    value: draft ?? savedValue,
    ready: isFetched,
    change: setDraft,
    flush,
    failed: save.isError,
  };
}

function InterestsStep({ interests }: { interests: ReturnType<typeof useInterests> }) {
  return (
    <section aria-labelledby="interests-heading" className="py-6">
      <h2 id="interests-heading" className={stepHeading}>
        1. What interests you?
      </h2>
      <p id="interests-hint" className={stepText}>
        In your own words. The AI rates every article by it. You can also say
        what you don&rsquo;t want.
      </p>
      <textarea
        aria-label="Your interests"
        aria-describedby="interests-hint"
        value={interests.value}
        disabled={!interests.ready}
        onChange={(e) => interests.change(e.target.value)}
        onBlur={() => void interests.flush()}
        rows={4}
        placeholder="For example: climate research, local politics, football. No celebrity gossip."
        className="mt-3 w-full px-3 py-2 border border-newspaper-300 bg-white text-newspaper-900 focus:outline-hidden focus:border-newspaper-900"
      />
      {interests.failed && (
        <p className="text-sm text-red-800 mt-1" role="alert">
          Your interests could not be saved. Try again.
        </p>
      )}
    </section>
  );
}

function SourcesStep() {
  const queryClient = useQueryClient();
  const { data: feeds = [] } = useQuery({ queryKey: ["feeds"], queryFn: getFeeds });
  const [address, setAddress] = useState("");
  // What was looked up: text typed since then is kept when it is added
  const looked = useRef("");
  const [choice, setChoice] = useState<DiscoverResult | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [note, setNote] = useState<string | null>(null);
  const [importFile, setImportFile] = useState<File | null>(null);

  const changed = () => {
    queryClient.invalidateQueries({ queryKey: ["feeds"] });
    queryClient.invalidateQueries({ queryKey: FIRST_STEPS_KEY });
  };

  const add = useMutation({
    mutationFn: async (offers: SourceOffer[]) => {
      for (const offer of offers) {
        await createFeed(
          {
            url: offer.url,
            source_type: offer.kind,
            ...(offer.title ? { title: offer.title } : {}),
          },
          { fetchLater: true }
        );
      }
    },
    onSuccess: () => {
      setAddress((now) => (now.trim() === looked.current ? "" : now));
      setChoice(null);
    },
    onSettled: changed,
  });

  const discover = useMutation({
    mutationFn: discoverSources,
    onSuccess: (found) => {
      const open = found.offers.filter((o) => !o.already_added);
      if (found.status !== "found" || found.offers.length === 0) {
        setNote(found.message || "Curio found no feed on this site.");
      } else if (open.length === 0) {
        setNote("You have added this source already.");
      } else if (open.length === 1) {
        add.mutate(open);
      } else {
        // Several feeds: the reader chooses
        setChoice(found);
        setSelected(new Set());
      }
    },
  });

  const remove = useMutation({ mutationFn: deleteFeed, onSettled: changed });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!address.trim()) return;
    setNote(null);
    setChoice(null);
    looked.current = address.trim();
    discover.mutate(address.trim());
  };

  const toggle = (url: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(url)) next.delete(url);
      else next.add(url);
      return next;
    });
  const chosen =
    choice?.offers.filter((o) => !o.already_added && selected.has(o.url)) ?? [];
  const busy = discover.isPending || add.isPending;

  return (
    <section aria-labelledby="sources-heading" className="py-6">
      <h2 id="sources-heading" className={stepHeading}>
        2. Where does your news come from?
      </h2>
      <p id="sources-hint" className={stepText}>
        Enter a news site. Curio finds its feed.
      </p>
      <form onSubmit={submit} className="mt-3 flex gap-2">
        <input
          type="text"
          inputMode="url"
          aria-label="News site"
          aria-describedby="sources-hint"
          value={address}
          onChange={(e) => setAddress(e.target.value)}
          placeholder="example.com"
          className="flex-1 min-w-0 min-h-11 px-3 py-2 border border-newspaper-300 bg-white text-newspaper-900 focus:outline-hidden focus:border-newspaper-900"
        />
        <button
          type="submit"
          disabled={busy || !address.trim()}
          className="inline-flex items-center gap-2 min-h-11 px-4 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
        >
          {busy ? (
            <Loader2 className="w-4 h-4 animate-spin" aria-hidden />
          ) : (
            <Plus className="w-4 h-4" aria-hidden />
          )}
          Add
        </button>
      </form>

      {busy && (
        <p className="text-sm text-newspaper-600 mt-2" role="status">
          {discover.isPending ? "Looking for the feed…" : "Adding…"}
        </p>
      )}
      {note && (
        <p className="text-sm text-newspaper-700 mt-2" role="status">
          {note}
        </p>
      )}
      {(discover.isError || add.isError) && (
        <p className="text-sm text-red-800 mt-2" role="alert">
          {discover.isError
            ? "Curio could not search this site. Check the address and try again."
            : "The source could not be added. Try again."}
        </p>
      )}

      {choice && (
        <div className="mt-4 space-y-3">
          <p className="text-sm font-medium">
            This site has {choice.offers.length} feeds. Choose the ones you want:
          </p>
          <ul className="space-y-2">
            {choice.offers.map((offer) => (
              <OfferItem
                key={offer.url}
                offer={offer}
                checked={selected.has(offer.url)}
                onToggle={() => toggle(offer.url)}
              />
            ))}
          </ul>
          <div className="flex gap-4 items-center">
            <button
              type="button"
              onClick={() => add.mutate(chosen)}
              disabled={chosen.length === 0 || add.isPending}
              className="min-h-11 px-4 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
            >
              {chosen.length > 1 ? `Add ${chosen.length} feeds` : "Add feed"}
            </button>
            <button type="button" onClick={() => setChoice(null)} className={link}>
              Cancel
            </button>
          </div>
        </div>
      )}

      {feeds.length > 0 && (
        <ul className="mt-4 divide-y divide-newspaper-200 border-y border-newspaper-200">
          {feeds.map((feed) => {
            const name = feed.title || feed.source_title || feed.url;
            return (
              <li key={feed.id} className="flex items-center gap-3 py-2">
                <span className="flex-1 min-w-0 truncate text-newspaper-900">
                  {name}
                </span>
                <button
                  type="button"
                  onClick={() => remove.mutate(feed.id)}
                  disabled={remove.isPending}
                  aria-label={`Remove ${name}`}
                  className={`${link} min-h-11 px-1 text-sm disabled:opacity-50`}
                >
                  Remove
                </button>
              </li>
            );
          })}
        </ul>
      )}

      <label className={`${link} inline-block mt-3 text-sm focus-within:outline-2 focus-within:outline-newspaper-900`}>
        Import a feed list from another reader
        <input
          type="file"
          accept=".opml,.xml,text/x-opml,application/xml,text/xml"
          className="sr-only"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) setImportFile(file);
          }}
        />
      </label>
      {importFile && (
        <div className="mt-3">
          <FeedListImport
            key={`${importFile.name}-${importFile.lastModified}-${importFile.size}`}
            file={importFile}
            fetchLater
            onClose={() => {
              setImportFile(null);
              queryClient.invalidateQueries({ queryKey: FIRST_STEPS_KEY });
            }}
          />
        </div>
      )}
    </section>
  );
}

function SectionsStep() {
  const queryClient = useQueryClient();
  const { data: categories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
  });
  // Sections being saved; the others can be tapped meanwhile
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const toggle = useMutation({
    mutationFn: async (index: number) => {
      const section = SECTIONS[index];
      const existing = categories.find((c) => c.slug === section.slug);
      if (existing) await deleteCategory(existing.id);
      else
        await createCategory({
          name: section.name,
          slug: section.slug,
          description: section.description,
          display_order: index,
        });
    },
    onMutate: (index) =>
      setBusy((prev) => new Set(prev).add(SECTIONS[index].slug)),
    onSettled: async (_data, _error, index) => {
      await queryClient.invalidateQueries({ queryKey: ["categories"] });
      setBusy((prev) => {
        const next = new Set(prev);
        next.delete(SECTIONS[index].slug);
        return next;
      });
    },
  });

  return (
    <section aria-labelledby="sections-heading" className="py-6">
      <h2 id="sections-heading" className={stepHeading}>
        3. Which sections do you want?
      </h2>
      <p className={stepText}>
        Tap the ones you like, or none. The AI sorts the articles into them.
      </p>
      <div className="mt-3 flex flex-wrap gap-2" role="group" aria-labelledby="sections-heading">
        {SECTIONS.map((section, index) => {
          const chosen = categories.some((c) => c.slug === section.slug);
          return (
            <button
              key={section.slug}
              type="button"
              aria-pressed={chosen}
              aria-busy={busy.has(section.slug)}
              onClick={() => {
                if (!busy.has(section.slug)) toggle.mutate(index);
              }}
              className={`inline-flex items-center gap-1.5 min-h-11 px-4 border transition-colors aria-busy:cursor-wait ${
                chosen
                  ? "bg-newspaper-900 border-newspaper-900 text-white"
                  : "bg-white border-newspaper-300 text-newspaper-800 hover:border-newspaper-900"
              }`}
            >
              {chosen && <Check className="w-4 h-4" aria-hidden />}
              {section.name}
            </button>
          );
        })}
      </div>
      {toggle.isError && (
        <p className="text-sm text-red-800 mt-2" role="alert">
          The section could not be changed. Try again.
        </p>
      )}
    </section>
  );
}

/** The skip link: the reader sets Curio up in Settings instead */
function useSkip(beforeSkip?: () => Promise<void>) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return useMutation({
    mutationFn: async () => {
      await beforeSkip?.();
      return skipFirstSteps();
    },
    onSuccess: (steps) => {
      queryClient.setQueryData(FIRST_STEPS_KEY, steps);
      navigate("/settings");
    },
  });
}

function SetupView() {
  const queryClient = useQueryClient();
  const interests = useInterests();
  const { data: feeds = [] } = useQuery({ queryKey: ["feeds"], queryFn: getFeeds });
  const skip = useSkip(interests.flush);
  const start = useMutation({
    mutationFn: async () => {
      // The first articles are rated by the interests just typed
      await interests.flush();
      return startFirstNewspaper();
    },
    onSuccess: (steps) => {
      queryClient.setQueryData(FIRST_STEPS_KEY, steps);
      queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });
  const hasSource = feeds.length > 0;

  return (
    <>
      <header className="pb-2">
        <h1 className="font-serif text-3xl font-bold text-newspaper-900">
          Set up your newspaper
        </h1>
        <p className="text-newspaper-600 mt-2">
          Three short steps. You can change everything later in Settings.
        </p>
      </header>
      <div className="divide-y divide-newspaper-300 border-b border-newspaper-300">
        <InterestsStep interests={interests} />
        <SourcesStep />
        <SectionsStep />
      </div>
      <div className="pt-6 text-center">
        <button
          type="button"
          onClick={() => start.mutate()}
          disabled={!hasSource || start.isPending}
          aria-describedby={hasSource ? undefined : "needs-source"}
          className="w-full min-h-12 px-4 bg-newspaper-900 text-white font-serif text-lg hover:bg-newspaper-700 transition-colors disabled:opacity-50"
        >
          Make my first newspaper
        </button>
        {!hasSource && (
          <p id="needs-source" className="text-sm text-newspaper-600 mt-2">
            Add a news site first.
          </p>
        )}
        {start.isError && (
          <p className="text-sm text-red-800 mt-2" role="alert">
            The newspaper could not be started. Try again.
          </p>
        )}
        <button
          type="button"
          onClick={() => skip.mutate()}
          disabled={skip.isPending}
          className={`${link} mt-4 min-h-11 text-sm`}
        >
          Skip, I&rsquo;ll do it in Settings
        </button>
      </div>
    </>
  );
}

function Problem({ steps }: { steps: Steps }) {
  const queryClient = useQueryClient();
  const reopen = useMutation({
    mutationFn: reopenFirstSteps,
    onSuccess: (next) => queryClient.setQueryData(FIRST_STEPS_KEY, next),
  });
  const backToSources = (
    <button
      type="button"
      onClick={() => reopen.mutate()}
      disabled={reopen.isPending}
      className="mt-4 min-h-11 px-4 bg-newspaper-900 text-white hover:bg-newspaper-700 transition-colors disabled:opacity-50"
    >
      Back to your sources
    </button>
  );

  let title: string;
  let body: React.ReactNode;
  switch (steps.problem) {
    case "sources_unreadable":
      title = "None of your sources could be read.";
      body = (
        <>
          <p>Check the addresses, or add another news site.</p>
          {backToSources}
        </>
      );
      break;
    case "no_articles":
      title = "Your sources have no articles from the last week.";
      body = (
        <>
          <p>Add a news site that publishes more often.</p>
          {backToSources}
        </>
      );
      break;
    case "edition_empty":
      title = "Nothing from your sources fits your interests yet.";
      body = (
        <>
          <p>
            Curio rated {steps.rated} articles, but none from the last day is
            close enough to your interests. Describe your interests more
            broadly, or add another news site.
          </p>
          {backToSources}
        </>
      );
      break;
    case "ai_failing":
      title = "The AI cannot rate your articles.";
      body = steps.ai_error_kind ? (
        <p>
          {AI_PROBLEMS[steps.ai_error_kind]} Fix the AI settings of this Curio
          installation; your newspaper is made as soon as the AI works.
        </p>
      ) : (
        <p>
          The administrator of this Curio has to look at its AI settings. Your
          newspaper is made as soon as the AI works.
        </p>
      );
      break;
    case "limit_reached":
      title = "Your daily AI limit is reached.";
      body = (
        <p>
          Rating continues
          {steps.resets_at ? ` ${localTimeAhead(steps.resets_at)}` : " tomorrow"}
          , and then your newspaper is made.
        </p>
      );
      break;
    default:
      title = "Your articles could not be rated yet.";
      body = <p>Curio tries again with its next update, within the hour.</p>;
  }
  return (
    <div role="alert" className="mt-6 text-newspaper-700 space-y-1">
      <p className="font-serif text-lg font-bold text-newspaper-900">{title}</p>
      {body}
    </div>
  );
}

function ProgressView({ steps }: { steps: Steps }) {
  const skip = useSkip();
  const { articles, rated } = steps;
  const share = articles > 0 ? Math.round((rated / articles) * 100) : 0;
  return (
    <div className="text-center">
      <h1 className="font-serif text-3xl font-bold text-newspaper-900">
        {steps.problem
          ? "Your first newspaper is not there yet"
          : "Your first newspaper is being made"}
      </h1>
      {steps.problem ? (
        <div className="text-left">
          <Problem steps={steps} />
          <button
            type="button"
            onClick={() => skip.mutate()}
            disabled={skip.isPending}
            className={`${link} mt-6 min-h-11 text-sm`}
          >
            Skip, I&rsquo;ll do it in Settings
          </button>
        </div>
      ) : (
        <>
          <div
            role="progressbar"
            aria-label="Articles rated"
            aria-valuemin={0}
            aria-valuemax={articles}
            aria-valuenow={rated}
            className="mt-8 h-2 w-full bg-newspaper-200"
          >
            <div
              className="h-full bg-newspaper-900 transition-[width] duration-500 motion-reduce:transition-none"
              style={{ width: `${share}%` }}
            />
          </div>
          <p className="mt-3 text-newspaper-800" role="status">
            {articles > 0
              ? `${rated} of ${articles} articles rated`
              : "Fetching the articles of your sources…"}
          </p>
          <p className="mt-6 text-sm text-newspaper-600">
            You can close this page. Curio carries on.
          </p>
        </>
      )}
    </div>
  );
}

/** A new reader's first steps, shown on Today instead of the empty page */
export default function FirstSteps({ steps }: { steps: Steps }) {
  return (
    <div className="max-w-xl mx-auto py-4">
      {steps.step === "making" ? <ProgressView steps={steps} /> : <SetupView />}
    </div>
  );
}
