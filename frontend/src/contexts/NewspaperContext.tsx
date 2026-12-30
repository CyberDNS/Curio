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
}

const NewspaperContext = createContext<NewspaperContextType | undefined>(
  undefined
);

export function NewspaperProvider({ children }: { children: ReactNode }) {
  const [selectedDate, setDate] = useState(startOfDay(new Date()));
  // A date picked by hand stays; Today follows the calendar
  const followsToday = useRef(true);

  const setSelectedDate = useCallback((date: Date) => {
    followsToday.current = isSameDay(date, new Date());
    setDate(date);
  }, []);

  // Coming back to the tab after the date changed shows today's edition
  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState !== "visible" || !followsToday.current) {
        return;
      }
      const today = startOfDay(new Date());
      setDate((current) => (isSameDay(current, today) ? current : today));
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () =>
      document.removeEventListener("visibilitychange", onVisibilityChange);
  }, []);

  return (
    <NewspaperContext.Provider value={{ selectedDate, setSelectedDate }}>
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
