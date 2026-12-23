const DAY = 24 * 60 * 60 * 1000;

/** A date the way people say it: "today, 4:21 PM", "yesterday, 9:05 AM", "12 Mar", "12 Mar 2025". */
export function when(iso: string, now = new Date()): string {
  const date = new Date(iso);
  const time = date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (date.toDateString() === now.toDateString()) return `today, ${time}`;
  if (date.toDateString() === new Date(now.getTime() - DAY).toDateString()) return `yesterday, ${time}`;
  const year = date.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year });
}
