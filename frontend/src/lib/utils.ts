import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatSpeed(bps?: number | null): string {
  const val = Number(bps || 0);
  if (val <= 0) return "0 B/s";
  const units = ["B/s", "KB/s", "MB/s", "GB/s"];
  let idx = 0;
  let scaled = val;
  while (scaled >= 1024 && idx < units.length - 1) {
    scaled /= 1024;
    idx += 1;
  }
  return `${idx === 0 ? Math.round(scaled) : scaled.toFixed(1)} ${units[idx]}`;
}

export function stripHtml(text?: string | null): string {
  if (!text) return "";
  const withSpaces = text
    .replace(/<\s*br\s*\/?\s*>/gi, " ")
    .replace(/<\/\s*p\s*>\s*<\s*p[^>]*>/gi, " ")
    .replace(/<[^>]+>/g, "");
  if (typeof document !== "undefined" && withSpaces.includes("&")) {
    const el = document.createElement("textarea");
    el.innerHTML = withSpaces;
    return el.value.replace(/\s+/g, " ").trim();
  }
  return withSpaces.replace(/\s+/g, " ").trim();
}

export function coverProxyUrl(url?: string | null): string | undefined {
  if (!url) return undefined;
  const trimmed = url.trim();
  if (!trimmed) return undefined;
  if (trimmed.startsWith("/")) return trimmed;
  if (/^https?:\/\//i.test(trimmed)) {
    return `/api/cover?url=${encodeURIComponent(trimmed)}`;
  }
  return undefined;
}
