import { addDays, format, isSameDay } from "date-fns";
import { parseServerDate } from "./serverTime";

const compact = new Intl.NumberFormat("en", {
  notation: "compact",
  maximumFractionDigits: 1,
});

/** "12", "3.4K", "1.2M": a token count that fits a narrow line. */
export function formatTokens(tokens: number): string {
  return compact.format(tokens);
}

export function articleCount(n: number): string {
  return n === 1 ? "1 article" : `${n} articles`;
}

/** "today at 01:00", "tomorrow at 01:00": a coming server time in local time. */
export function localTimeAhead(value: string, now: Date = new Date()): string {
  const date = parseServerDate(value);
  const time = format(date, "HH:mm");
  if (isSameDay(date, now)) return `today at ${time}`;
  if (isSameDay(date, addDays(now, 1))) return `tomorrow at ${time}`;
  return format(date, "d MMM 'at' HH:mm");
}

/** What a reader is told when their daily AI limit stops the rating. */
export function limitReachedText(resetsAt: string): string {
  return (
    "Your daily AI limit is reached. " +
    `Rating continues ${localTimeAhead(resetsAt)}.`
  );
}
