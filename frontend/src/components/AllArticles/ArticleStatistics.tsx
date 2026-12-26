import type { ArticleStats } from "./articleFilters";

export default function ArticleStatistics({ stats }: { stats: ArticleStats }) {
  const tiles = [
    { value: stats.total, label: "Total Articles", color: "text-newspaper-900" },
    { value: stats.processed, label: "Processed", color: "text-green-700" },
    { value: stats.unprocessed, label: "Unprocessed", color: "text-orange-600" },
    { value: stats.selected, label: "AI Selected", color: "text-blue-700" },
    { value: stats.duplicates, label: "Duplicates", color: "text-purple-700" },
  ];

  return (
    <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
      {tiles.map((tile) => (
        <div key={tile.label} className="border border-newspaper-300 p-4 bg-white">
          <div className={`text-2xl font-bold ${tile.color}`}>{tile.value}</div>
          <div className="text-sm text-newspaper-600">{tile.label}</div>
        </div>
      ))}
    </div>
  );
}
