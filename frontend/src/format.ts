const date = new Intl.DateTimeFormat("en", { day: "numeric", month: "short", year: "numeric" });
const dateTime = new Intl.DateTimeFormat("en", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export const formatDate = (iso: string | null) => (iso ? date.format(new Date(iso)) : "Unknown");
export const formatDateTime = (iso: string) => dateTime.format(new Date(iso));
export const formatUsd = (amount: number) =>
  amount.toLocaleString("en", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: amount > 0 && amount < 0.1 ? 4 : 2,
  });
export const formatPercent = (probability: number) => `${Math.round(probability * 100)}%`;
/** "semi_senior" as "Semi senior". */
export const formatLabel = (value: string) => capitalize(value.replaceAll("_", " "));
export const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
