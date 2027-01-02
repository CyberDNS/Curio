/** "rss": an RSS or Atom feed; "news_sitemap": a site's news sitemap;
 * "topic": a news search for words, in a language, region and site */
export type SourceType = "rss" | "news_sitemap" | "topic";

export interface Feed {
  id: number;
  url: string;
  source_type?: SourceType;
  title: string | null;
  source_title: string | null;
  /** Only for a topic: what it searches for */
  topic_words?: string | null;
  topic_language?: string | null;
  topic_region?: string | null;
  topic_site?: string | null;
  description: string | null;
  is_active: boolean;
  /** Last successful fetch */
  last_fetched: string | null;
  /** Short reason why the last fetch failed; null after a success */
  last_error?: string | null;
  last_error_at?: string | null;
  /** Since when the feed has been failing without a success */
  failing_since?: string | null;
  /** A topic whose search service asks to search less often (temporary) */
  search_busy?: boolean;
  /** When a topic that is busy or not searched yet is searched next */
  next_search_at?: string | null;
  /** Just added: being fetched (or searched) and rated right now */
  fetching_now?: boolean;
  /** A working address Curio found on the site while the feed was failing */
  suggested_url?: string | null;
  suggested_source_type?: SourceType | null;
  /** When Curio last searched the site for a new address */
  rediscovered_at?: string | null;
  /** The reader pays for this source: its articles carry no paywall mark */
  is_subscribed?: boolean;
  /**
   * The reader's own secret address for a paid source. url is then only the
   * site's host with a marker: the address itself is never sent back.
   */
  is_personal?: boolean;
  /** When the feed sends only a short text, Curio reads the article's page for the AI */
  load_full_text?: boolean;
  fetch_interval: number;
  created_at: string;
  updated_at: string;
}

/** The paid source the reader ran into most often lately */
export interface WorthSubscribing {
  feed_id: number;
  source: string;
  article_count: number;
  days: number;
}

export interface Category {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  display_order: number;
  created_at: string;
  updated_at: string;
}

/** Another article of the same story, listed under the story's lead */
export interface StorySource {
  id: number;
  title: string;
  llm_title: string | null;
  link: string;
  feed_source_title: string | null;
  source_name?: string | null; // source title, else the feed's title
  language: string | null; // ISO 639-1, when known
  is_paywalled: boolean;
  is_read: boolean;
  is_dismissed?: boolean;
  /** Before the story's newest update: what the reader already saw of it */
  earlier?: boolean;
  image_url?: string | null; // the source's main picture
}

/** What the reader did with an article, as the All page filters by it */
export type ReaderState =
  | "not_seen"
  | "opened"
  | "dismissed"
  | "saved"
  | "downvoted"
  | "waiting";

/** How many articles each reader state matches; `all` counts them all */
export type ReaderStateCounts = Record<ReaderState | "all", number>;

export interface Article {
  id: number;
  feed_id: number;
  category_id: number | null;
  // Original RSS data
  title: string;
  link: string;
  description?: string | null; // Not returned in list views
  content?: string | null; // Not returned in list views
  author: string | null;
  published_date: string | null;
  image_url: string | null;
  // LLM-enhanced data
  llm_title: string | null;
  llm_subtitle: string | null;
  llm_summary: string | null;
  llm_category_suggestion?: string | null; // Not returned in list views
  image_urls: string[] | null;
  // Analysis
  summary: string | null;
  relevance_score: number; // >= 0.6 means "recommended"
  // User feedback and score adjustment
  user_vote: number; // 0 = neutral, -1 = downvote
  vote_updated_at?: string | null; // Not returned in list views
  adjusted_relevance_score: number | null; // Final score after downvote adjustment
  score_adjustment_reason: string | null; // Brief explanation for UI
  // Feed source information
  feed_source_title: string | null;
  /** Behind a paywall the reader does not subscribe to */
  is_paywalled?: boolean;
  /** The article's language (ISO 639-1), when known */
  language?: string | null;
  /** The story's other articles; only on the newspaper, under the lead */
  story_sources?: StorySource[];
  /** How many distinct sources cover the story; only on the newspaper */
  source_count?: number;
  // Duplicate detection
  is_duplicate: boolean;
  duplicate_of_id: number | null;
  title_embedding?: string | null; // JSON string of embedding vector - only in full article view
  /** Only in the related articles of a story: this article leads it */
  leads_story?: boolean;
  /** Only in the related articles of a story: before its newest update */
  earlier?: boolean;
  /** Brought its story back as an update: the newest article its story had
   * when the update came */
  update_of_id?: number | null;
  /** On the newspaper, the lead of a story that came back as an update:
   * the article the reader had seen */
  update_of?: StorySource | null;
  // Newspaper tracking
  newspaper_appearances?: Record<string, string> | null; // { "2025-11-22": "today" | "technology" | ... } - only in full article view
  // Metadata
  is_read: boolean; // false = "NEW" article, true = opened
  /** When the reader first clicked through to the source */
  opened_at?: string | null;
  is_dismissed: boolean; // taken off the front page by the reader, no vote
  is_shown: boolean; // seen: was on screen; leaves the next front page
  /** Today only: a loosely related story (score band 0.4-0.6) */
  widens_view?: boolean;
  /** The section of such a story, if it has one */
  widens_view_section?: string | null;
  /** Only on the newspaper pages: whether the reader saved it */
  is_saved?: boolean;
  saved_article_id?: number | null;
  created_at: string;
  updated_at: string;
}

export interface ScoreAdjustmentExplanation {
  explanation: string;
  has_adjustment: boolean;
  original_score?: number;
  adjusted_score?: number;
  brief_reason?: string;
  key_points?: string[];
  similarity_score?: number;
  similar_article_title?: string;
}

export interface UserSettings {
  id: number;
  key: string;
  value: string;
  created_at: string;
  updated_at: string;
}

export interface FeedCreate {
  url?: string;
  source_type?: SourceType;
  topic_words?: string;
  topic_language?: string | null;
  topic_region?: string | null;
  topic_site?: string | null;
  title?: string;
  source_title?: string;
  description?: string;
  is_active?: boolean;
  fetch_interval?: number;
  /** The reader's own secret address for a source they pay for */
  is_personal?: boolean;
}

export interface CategoryCreate {
  name: string;
  slug: string;
  description?: string;
  display_order?: number;
}

export interface SettingsCreate {
  key: string;
  value: string;
}

export interface NewspaperStructure {
  today: number[];
  categories: Record<string, number[]>;
  /** The loosely related stories of "today" */
  widening?: number[];
}

export interface Newspaper {
  id: number;
  user_id: number;
  date: string;
  structure: NewspaperStructure;
  created_at: string;
  updated_at: string;
  /** The asked section's articles, when the edition was asked for with one */
  articles?: Article[] | null;
}

export interface Tag {
  id: number;
  name: string;
  user_id: number;
  created_at: string;
  usage_count?: number;
}

export interface SavedArticle {
  id: number;
  user_id: number;
  article_id: number;
  saved_at: string;
  tags: Tag[];
}

export interface SavedArticleWithArticle extends SavedArticle {
  article: Article;
}

export interface SavedArticleCreate {
  article_id: number;
  tag_names?: string[];
}

export interface SavedArticleUpdateTags {
  tag_names: string[];
}

export interface FetchFeedsResult {
  success: boolean;
  message: string;
  new_articles: number;
  error: string | null;
}

export type AIErrorKind =
  | "key_rejected"
  | "model_unavailable"
  | "rate_limited"
  | "unreachable"
  | "other";

export interface OperatorStatus {
  ai: {
    failing: boolean;
    error_kind: AIErrorKind | null;
    failing_since: string | null;
    last_success_at: string | null;
  };
  storage: {
    full: boolean;
    full_since: string | null;
    // The data folder is not mapped: the database is lost with the next update
    data_unmapped?: boolean;
  };
  /** Only when the server reads a newsletter mailbox */
  mailbox?: MailboxStatus | null;
}

export type MailboxErrorKind =
  | "login_refused"
  | "unreachable"
  | "folder_missing"
  | "encryption_failed"
  | "other";

export interface MailboxStatus {
  failing: boolean;
  error_kind: MailboxErrorKind | null;
  failing_since: string | null;
  last_success_at: string | null;
}

/** The signed-in user's AI use today (UTC) */
export interface OwnAIUsage {
  articles_today: number;
  tokens_today: number;
  /** Articles per day; null for no limit */
  daily_limit: number | null;
  limit_reached: boolean;
  /** When the next day begins and rating continues */
  resets_at: string;
}

/** Why articles may be missing, for the signed-in user */
export interface AppStatus {
  waiting_articles: number;
  failing_feeds: number;
  ratings_delayed: boolean;
  /** Only sent to operators */
  operator: OperatorStatus | null;
  ai_usage?: OwnAIUsage | null;
  /** The server reads a newsletter mailbox: readers can receive newsletters */
  newsletters?: boolean;
  /** New sources of the reader are being fetched and rated right now */
  fetching_new_sources?: boolean;
  /** Version of the running backend, e.g. 1.10.0 or 1.10.1-dev.20261226153012 */
  version: string;
}

export interface PreviewArticle {
  title: string;
  link: string;
  published_date: string | null;
}

/** A source Curio found on a site, offered for adding */
export interface SourceOffer {
  kind: SourceType;
  url: string;
  title: string;
  article_count: number;
  latest: PreviewArticle[];
  already_added: boolean;
}

export interface DiscoverResult {
  status:
    | "found"
    | "nothing_found"
    | "unreachable"
    | "timeout"
    | "refused"
    | "robots"
    | "blocked"
    | "invalid";
  message: string;
  offers: SourceOffer[];
}

/** What a topic searches for */
export interface TopicRequest {
  words: string;
  language?: string | null;
  region?: string | null;
  site?: string | null;
}

export interface TopicPreviewArticle {
  title: string;
  link: string;
  publisher: string | null;
  published_date: string | null;
}

export interface TopicPreview {
  /** busy, unreachable: the topic can still be followed; refused: the search
   * service does not accept the search words */
  status: "found" | "nothing_found" | "busy" | "unreachable" | "refused" | "failed";
  message: string;
  articles: TopicPreviewArticle[];
  already_added: boolean;
}

export interface Choice {
  code: string;
  name: string;
}

/** The search service that receives a topic's words, and the form's choices */
export interface TopicOptions {
  /** null: topics are switched off on this server */
  service: { name: string; url: string } | null;
  languages: Choice[];
  regions: Choice[];
  default_language: string | null;
  daily_articles: number;
}

/** A user of the instance, as administrators see them */
export interface AdminUser {
  id: number;
  name: string | null;
  email: string;
  state: "active" | "pending" | "deactivated";
  is_admin: boolean;
  /** The signed-in administrator themselves */
  is_me: boolean;
  created_at: string | null;
  last_login: string | null;
  /** Rated articles and reported tokens, today (UTC) and over 30 days */
  ai_usage: {
    articles_today: number;
    tokens_today: number;
    articles_30_days: number;
    tokens_30_days: number;
  };
  ai_limit: UserAILimit & {
    /** The limit that applies; null for no limit */
    effective: number | null;
  };
}

/** A user's daily AI limit: the instance's default, none, or their own number */
export interface UserAILimit {
  mode: "default" | "none" | "own";
  value: number | null;
}

/** Who may sign up: everyone the login provider accepts, or approved users only */
export type SignupMode = "open" | "approval";

export interface AdminActionResult {
  message: string;
  details: Record<string, number>;
}

/** A subject Curio holds back: one article the reader voted down */
export interface LearnedSubject {
  article_id: number;
  title: string;
  source: string | null;
  downvoted_at: string | null;
  /** How many of the reader's articles are scored lower because of it */
  held_back: number;
}

/** A source Curio learned to prefer (level > 0) or to put lower (level < 0) */
export interface LearnedSource {
  feed_id: number;
  name: string | null;
  level: number;
}

/** A subject the reader opens often: a group of similar opened articles */
export interface OpenedSubject {
  /** The remembered opens in the group, sent back to forget them */
  open_ids: number[];
  opens: number;
  last_opened_at: string;
  example_titles: string[];
  sources: string[];
  /** How many of the reader's current articles it raises */
  raises: number;
}

export interface Learned {
  subjects: LearnedSubject[];
  opened: OpenedSubject[];
  sources: LearnedSource[];
}

/** How a newsletter's issue becomes articles */
export type NewsletterMode = "auto" | "single" | "links";

/** A sender the reader approved: one of their sources */
export interface Newsletter {
  id: number;
  name: string;
  sender: string;
  mode: NewsletterMode;
  /** False: stopped by the reader, its emails are dropped */
  is_active: boolean;
  /** The sender's own way to unsubscribe: an https or a mailto link */
  unsubscribe_url: string | null;
  last_issue_at: string | null;
}

/** An email from a sender the reader has not approved yet */
export interface WaitingEmail {
  id: number;
  sender: string;
  sender_name: string | null;
  subject: string | null;
  sent_at: string | null;
  received_at: string;
}

/** An email made safe for the reading view; images in data-src */
export interface ReadingView {
  title: string;
  source: string | null;
  sent_at: string | null;
  html: string;
}

// A feed list (OPML file) from another RSS reader
export interface ListedSource {
  url: string;
  name: string;
  // "new": can be added; "already_added": the reader has it; "unusable": see reason
  status: "new" | "already_added" | "unusable";
  reason?: string | null;
}

export interface FeedListPreview {
  sources: ListedSource[];
  // The reader's daily AI limit (articles per day), null without one
  daily_limit: number | null;
}

export interface FeedListImportResult {
  added: number;
  not_added: ListedSource[];
}

// What an export holds, and what it leaves out
export interface FeedListSummary {
  exported: number;
  personal: number;
  newsletters: number;
  topics: number;
  news_sitemaps: number;
}

/** Where the reader is in the first steps on the front page */
export interface FirstSteps {
  /** setup: the three steps; making: the first newspaper is being made */
  step: "setup" | "making" | "none";
  sources: number;
  /** While the first newspaper is being made: the reader's articles so far */
  articles: number;
  rated: number;
  /** Why the first newspaper is not coming */
  problem?:
    | "ai_failing"
    | "limit_reached"
    | "sources_unreadable"
    | "no_articles"
    | "not_rated"
    | "edition_empty"
    | null;
  /** Only for administrators, with ai_failing */
  ai_error_kind?: AIErrorKind | null;
  /** With limit_reached: when rating continues */
  resets_at?: string | null;
}
