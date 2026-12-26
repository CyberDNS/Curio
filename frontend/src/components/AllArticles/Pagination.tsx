interface PaginationProps {
  page: number;
  totalPages: number;
  onPageChange: (page: number) => void;
}

/** Previous / Next, shown only when there is more than one page */
export default function Pagination({
  page,
  totalPages,
  onPageChange,
}: PaginationProps) {
  if (totalPages <= 1) return null;

  return (
    <div className="flex justify-center gap-2 items-center">
      <button
        onClick={() => onPageChange(Math.max(0, page - 1))}
        disabled={page === 0}
        className="px-4 py-2 bg-newspaper-900 text-white disabled:opacity-50 disabled:cursor-not-allowed hover:bg-newspaper-700 transition-colors"
      >
        Previous
      </button>
      <span className="text-sm text-newspaper-600">
        Page {page + 1} of {totalPages}
      </span>
      <button
        onClick={() => onPageChange(Math.min(totalPages - 1, page + 1))}
        disabled={page === totalPages - 1}
        className="px-4 py-2 bg-newspaper-900 text-white disabled:opacity-50 disabled:cursor-not-allowed hover:bg-newspaper-700 transition-colors"
      >
        Next
      </button>
    </div>
  );
}
