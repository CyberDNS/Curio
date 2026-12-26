import { formatDistanceToNow } from "date-fns";

/** The server sends UTC times without a time zone; read them as UTC. */
export function parseServerDate(value: string): Date {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
}

/** "3 days", "about 2 hours": how long ago a server time was. */
export function durationSince(value: string): string {
  return formatDistanceToNow(parseServerDate(value));
}

/** "about 2 hours ago": a server time relative to now. */
export function timeAgo(value: string): string {
  return formatDistanceToNow(parseServerDate(value), { addSuffix: true });
}
