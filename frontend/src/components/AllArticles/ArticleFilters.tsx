import type { ReactNode } from "react";
import type { Category, Feed } from "../../types";
import type { ArticleStats, FilterType } from "./articleFilters";

const SELECT_CLASS =
  "w-full px-3 py-2 border border-newspaper-300 bg-white text-newspaper-900 focus:outline-hidden focus:ring-2 focus:ring-newspaper-600";

interface ArticleFiltersProps {
  stats: ArticleStats;
  categories: Category[];
  feeds: Feed[];
  filter: FilterType;
  onFilterChange: (filter: FilterType) => void;
  daysBack: number;
  onDaysBackChange: (days: number) => void;
  selectedCategoryId: number | null;
  onCategoryChange: (categoryId: number | null) => void;
  selectedFeedId: number | null;
  onFeedChange: (feedId: number | null) => void;
}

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
      onClick={onClick}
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

/** Days back, category and source selects, and the status filter buttons */
export default function ArticleFilters({
  stats,
  categories,
  feeds,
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

  return (
    <div className="space-y-4">
      {/* Advanced Filters Row */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div>
          <label className="block text-sm font-semibold text-newspaper-900 mb-2">
            Days Back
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

      {/* Status Filters */}
      <div>
        <div className="text-sm font-semibold text-newspaper-900 mb-2">
          Filter by Status
        </div>
        <div className="flex gap-2 flex-wrap">
          <StatusButton {...statusButton("all")}>All ({stats.total})</StatusButton>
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
  );
}
