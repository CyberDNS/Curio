import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import PageHeader from "../components/Layout/PageHeader";
import NewspaperView from "../components/Articles/NewspaperView";
import { ArticleViewToggle, useViewMode } from "../components/Articles";
import FirstSteps, { FIRST_STEPS_KEY } from "../components/FirstSteps/FirstSteps";
import { getFirstSteps } from "../services/api";

/** How often the page asks how far the first newspaper is */
export const FIRST_NEWSPAPER_CHECK_MS = 3000;

export default function HomePage() {
  const { viewMode, toggleViewMode } = useViewMode("grid");
  const queryClient = useQueryClient();
  const { data: steps, isPending } = useQuery({
    queryKey: FIRST_STEPS_KEY,
    queryFn: getFirstSteps,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: (query) =>
      query.state.data?.step === "making" ? FIRST_NEWSPAPER_CHECK_MS : false,
  });

  // The first newspaper is there: the front page replaces the progress
  const wasMaking = useRef(false);
  const making = steps?.step === "making";
  useEffect(() => {
    if (wasMaking.current && !making) {
      queryClient.invalidateQueries({ queryKey: ["status"] });
      queryClient.invalidateQueries({ queryKey: ["categories"] });
    }
    wasMaking.current = making;
  }, [making, queryClient]);

  if (isPending) {
    return (
      <div className="flex justify-center items-center py-20">
        <Loader2 className="w-8 h-8 animate-spin text-newspaper-600" />
      </div>
    );
  }

  // Without an answer the newspaper shows, as before
  if (steps && steps.step !== "none") return <FirstSteps steps={steps} />;

  return (
    <div>
      <PageHeader
        title="Today"
        subtitle="Front page headlines and top stories • Curated by AI"
        actions={
          <ArticleViewToggle viewMode={viewMode} onToggle={toggleViewMode} />
        }
      />
      <NewspaperView showFallback={true} viewMode={viewMode} />
    </div>
  );
}
