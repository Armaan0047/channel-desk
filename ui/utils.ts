import { Row } from "./types";

export const asText = (v: any): string =>
  v == null
    ? ""
    : typeof v === "string" || typeof v === "number" || typeof v === "boolean"
      ? String(v)
      : JSON.stringify(v);

export function parseJson<T = Row>(raw: any, fallback: T): T {
  if (raw && typeof raw === "object") return raw as T;
  if (typeof raw !== "string" || !raw.trim()) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function fmtNum(n: any): string {
  if (n == null || n === "" || Number.isNaN(Number(n))) return "—";
  return Number(n).toLocaleString();
}

export function fmtTime(iso: any, tz = "Asia/Kolkata"): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString("en-IN", { timeZone: tz });
}

export function isTodayLocal(iso: any, tz = "Asia/Kolkata"): boolean {
  if (!iso) return false;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return false;
  const fmt = (x: Date) =>
    x.toLocaleDateString("en-CA", { timeZone: tz });
  return fmt(d) === fmt(new Date());
}
