import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  ReactNode,
} from "react";
import { isSameDay, startOfDay } from "date-fns";

interface NewspaperContextType {
  selectedDate: Date;
  setSelectedDate: (date: Date) => void;
  /**
   * Whether the reader follows Today rather than a date picked by hand. An
   * edition opened as Today stays Today past midnight until the date moves.
   */
  followsToday: boolean;
  /**
   * Moves the date to today when the reader follows Today and the calendar
   * day changed. Returns whether it moved.
   */
  catchUpWithToday: () => boolean;
}

const NewspaperContext = createContext<NewspaperContextType | undefined>(
  undefined
);

export function NewspaperProvider({ children }: { children: ReactNode }) {
  const [selectedDate, setDate] = useState(() => startOfDay(new Date()));
  // A date picked by hand stays; Today follows the calendar, but only moves
  // when the reader comes back, never while the page is being looked at
  const [followsToday, setFollowsToday] = useState(true);
  const current = useRef({ date: selectedDate, followsToday });

  const setSelectedDate = useCallback((date: Date) => {
    const follows = isSameDay(date, new Date());
    current.current = { date, followsToday: follows };
    setFollowsToday(follows);
    setDate(date);
  }, []);

  const catchUpWithToday = useCallback(() => {
    const today = startOfDay(new Date());
    if (!current.current.followsToday || isSameDay(current.current.date, today)) {
      return false;
    }
    current.current = { date: today, followsToday: true };
    setDate(today);
    return true;
  }, []);

  // Coming back after the date changed shows today's edition: the tab shown
  // again, the window focused again or the page restored from history
  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") catchUpWithToday();
    };
    const onReturn = () => {
      catchUpWithToday();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("focus", onReturn);
    window.addEventListener("pageshow", onReturn);
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("focus", onReturn);
      window.removeEventListener("pageshow", onReturn);
    };
  }, [catchUpWithToday]);

  return (
    <NewspaperContext.Provider
      value={{ selectedDate, setSelectedDate, followsToday, catchUpWithToday }}
    >
      {children}
    </NewspaperContext.Provider>
  );
}

export function useNewspaper() {
  const context = useContext(NewspaperContext);
  if (context === undefined) {
    throw new Error("useNewspaper must be used within a NewspaperProvider");
  }
  return context;
}
