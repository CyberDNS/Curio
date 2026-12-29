import type { ReactNode } from "react";
import type {
  Category,
  Feed,
  ReaderState,
  ReaderStateCounts,
} from "../../types";
import type { ArticleStats, FilterType } from "./articleFilters";
import ArticleStatistics from "./ArticleStatistics";

const SELECT_CLASS =
  "w-full px-3 py-2 border border-newspaper-300 bg-white text-newspaper-900 focus:outline-hidden focus:ring-2 focus:ring-newspaper-600";

interface ArticleFiltersProps {
  stats: ArticleStats;
  categories: Category[];
  feeds: Feed[];
  readerState: ReaderState | null;
  onReaderStateChange: (state: ReaderState | null) => void;
  stateCounts?: ReaderStateCounts;
  filter: FilterType;
  onFilterChange: (filter: FilterType) => void;
  daysBack: number;
  onDaysBackChange: (days: number) => void;
  selectedCategoryId: number | null;
  onCategoryChange: (categoryId: number | null) => void;
  selectedFeedId: number | null;
  onFeedChange: (feedId: number | null) => void;
}

/** The reader filters, in the reader's words: what they did with an article */
const READER_FILTERS: { value: ReaderState | null; label: string }[] = [
  { value: null, label: "All" },
  { value: "not_seen", label: "Not yet seen" },
  { value: "opened", label: "Opened" },
  { value: "dismissed", label: "Dismissed" },
  { value: "saved", label: "Saved" },
  { value: "downvoted", label: "Voted down" },
  { value: "waiting", label: "Waiting to be rated" },
];

function StatusButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`px-4 py-2 text-sm transition-colors ${
        active
          ? "bg-newspaper-900 text-white"
          : "bg-newspaper-200 text-newspaper-900 hover:bg-newspaper-300"
      }`}
    >
      {children}
    </button>
  );
}

/** What the reader did, next to the date; category and source below; how
 * far processing got folded under Details */
export default function ArticleFilters({
  stats,
  categories,
  feeds,
  readerState,
  onReaderStateChange,
  stateCounts,
  filter,
  onFilterChange,
  daysBack,
  onDaysBackChange,
  selectedCategoryId,
  onCategoryChange,
  selectedFeedId,
  onFeedChange,
}: ArticleFiltersProps) {
  const statusButton = (value: FilterType) => ({
    active: filter === value,
    onClick: () => onFilterChange(value),
  });
  const count = (value: ReaderState | null) => {
    const n = stateCounts?.[value ?? "all"];
    return n === undefined ? "" : ` (${n})`;
  };

  return (
    <div className="space-y-4">
      {/* What the reader did, next to the date */}
      <div className="flex flex-col md:flex-row md:items-end gap-4">
        <div className="flex-1">
          <div className="text-sm font-semibold text-newspaper-900 mb-2">
            Show
          </div>
          <div className="flex gap-2 flex-wrap">
            {READER_FILTERS.map(({ value, label }) => (
              <StatusButton
                key={label}
                active={readerState === value}
                onClick={() => onReaderStateChange(value)}
              >
                {label}
                {count(value)}
              </StatusButton>
            ))}
          </div>
        </div>

        <div className="md:w-48">
          <label className="block text-sm font-semibold text-newspaper-900 mb-2">
            Date
          </label>
          <select
            value={daysBack}
            onChange={(e) => onDaysBackChange(Number(e.target.value))}
            className={SELECT_CLASS}
          >
            <option value={1}>Last 24 hours</option>
            <option value={3}>Last 3 days</option>
            <option value={7}>Last week</option>
            <option value={14}>Last 2 weeks</option>
            <option value={30}>Last month</option>
            <option value={60}>Last 2 months</option>
            <option value={90}>Last 3 months</option>
          </select>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div>
          <label className="block text-sm font-semibold text-newspaper-900 mb-2">
            Category
          </label>
          <select
            value={selectedCategoryId || ""}
            onChange={(e) =>
              onCategoryChange(e.target.value ? Number(e.target.value) : null)
            }
            className={SELECT_CLASS}
          >
            <option value="">All Categories</option>
            {categories.map((category) => (
              <option key={category.id} value={category.id}>
                {category.name}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-sm font-semibold text-newspaper-900 mb-2">
            Source
          </label>
          <select
            value={selectedFeedId || ""}
            onChange={(e) =>
              onFeedChange(e.target.value ? Number(e.target.value) : null)
            }
            className={SELECT_CLASS}
          >
            <option value="">All Sources</option>
            {feeds.map((feed) => (
              <option key={feed.id} value={feed.id}>
                {feed.title}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* How far processing got: for looking into Curio, not for reading */}
      <details className="text-sm text-newspaper-700">
        <summary className="cursor-pointer select-none w-fit">Details</summary>
        <div className="mt-3 space-y-4">
          <ArticleStatistics stats={stats} />
          <div>
            <div className="text-sm font-semibold text-newspaper-900 mb-2">
              Processing
            </div>
            <div className="flex gap-2 flex-wrap">
              <StatusButton {...statusButton("all")}>
                Any ({stats.total})
              </StatusButton>
              <StatusButton {...statusButton("processed")}>
                Processed ({stats.processed})
              </StatusButton>
              <StatusButton {...statusButton("unprocessed")}>
                Unprocessed ({stats.unprocessed})
              </StatusButton>
              <StatusButton {...statusButton("selected")}>
                AI Selected ({stats.selected})
              </StatusButton>
              <StatusButton {...statusButton("unselected")}>
                Not Selected ({stats.processed - stats.selected})
              </StatusButton>
              <StatusButton {...statusButton("duplicates")}>
                Duplicates ({stats.duplicates})
              </StatusButton>
            </div>
          </div>
        </div>
      </details>
    </div>
  );
}
