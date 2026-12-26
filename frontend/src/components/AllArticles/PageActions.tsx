import { GitCompare, Newspaper } from "lucide-react";

interface PageActionsProps {
  fullUpdatePending: boolean;
  onFullUpdate: () => void;
  selectedCount: number;
  onCompare: () => void;
  onClearSelection: () => void;
}

/** The full update button, and Compare / Clear Selection once articles are ticked */
export default function PageActions({
  fullUpdatePending,
  onFullUpdate,
  selectedCount,
  onCompare,
  onClearSelection,
}: PageActionsProps) {
  return (
    <div className="flex items-center gap-3 flex-wrap">
      <button
        onClick={() => {
          onFullUpdate();
        }}
        disabled={fullUpdatePending}
        className="flex items-center gap-2 px-4 py-2 bg-blue-600 text-white hover:bg-blue-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        title="Run full update: fetch feeds, process articles, regenerate newspaper (runs in background)"
      >
        <Newspaper
          className={`w-4 h-4 ${fullUpdatePending ? "animate-pulse" : ""}`}
        />
        {fullUpdatePending ? "Starting..." : "Update & Regenerate Today"}
      </button>
      {selectedCount > 0 && (
        <>
          <button
            onClick={onCompare}
            disabled={selectedCount < 2}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 text-white hover:bg-blue-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            title="Compare selected articles"
          >
            <GitCompare className="w-4 h-4" />
            Compare ({selectedCount})
          </button>
          <button
            onClick={onClearSelection}
            className="px-4 py-2 border border-newspaper-300 hover:bg-newspaper-100 transition-colors"
          >
            Clear Selection
          </button>
        </>
      )}
    </div>
  );
}
