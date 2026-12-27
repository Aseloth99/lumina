/**
 * Numbers, sizes and times for the UI (pure; tested with node --test). Turkish writes "1,2 GB" and "%45", English
 * "1.2 GB" and "45%".
 */
import { t, type Lang } from "./i18n";

const local = (s: string, lang: Lang): string => (lang === "tr" ? s.replace(".", ",") : s);

/** The percent sign around a number that is already written out. */
export function pctText(value: number | string, lang: Lang): string {
  return lang === "tr" ? `%${value}` : `${value}%`;
}

const UNITS = ["B", "KB", "MB", "GB", "TB"];

/** "800 B", "512 KB", "10,4 MB", "1,25 GB": three digits at most, no needless zeros after big numbers. */
export function size(bytes: number, lang: Lang): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  let n = bytes;
  let unit = 0;
  // 1023.9 KB must not become "1024 KB"
  while (n >= 999.5 && unit < UNITS.length - 1) {
    n /= 1024;
    unit++;
  }
  const digits = unit < 2 ? 0 : n < 10 ? 2 : n < 100 ? 1 : 0;
  return `${local(n.toFixed(digits), lang)} ${UNITS[unit]}`;
}

/** "84,2 MB/sn" / "84.2 MB/s". */
export function rate(bytesPerSecond: number, lang: Lang): string {
  return `${size(Math.max(0, bytesPerSecond), lang)}/${lang === "tr" ? "sn" : "s"}`;
}

/** "8 sn", "2 dk 15 sn", "1 sa 3 dk", "2 gün": at most two units. */
export function duration(seconds: number, lang: Lang): string {
  const s = Math.max(0, Math.round(seconds));
  const u = lang === "tr" ? { s: "sn", m: "dk", h: "sa", d: "gün" } : { s: "s", m: "min", h: "h", d: "d" };
  if (s < 60) return `${s} ${u.s}`;
  if (s < 3600) return `${Math.floor(s / 60)} ${u.m}${s % 60 && s < 600 ? ` ${s % 60} ${u.s}` : ""}`;
  if (s < 86400) return `${Math.floor(s / 3600)} ${u.h}${Math.floor((s % 3600) / 60) ? ` ${Math.floor((s % 3600) / 60)} ${u.m}` : ""}`;
  return `${Math.floor(s / 86400)} ${u.d}`;
}

/** The length of a film as a clock: "0:07", "12:45", "1:02:03"; `tenths` adds ".4" the way the language writes it (the trim window). */
export function clock(seconds: number, tenths: Lang | false = false): string {
  const all = Math.max(0, tenths ? Math.round(seconds * 10) / 10 : Math.round(seconds));
  const s = Math.floor(all);
  const [h, m] = [Math.floor(s / 3600), Math.floor((s % 3600) / 60)];
  const two = (n: number) => String(n).padStart(2, "0");
  return (h ? `${h}:${two(m)}` : String(m)) + `:${two(s % 60)}` + (tenths ? `${tenths === "tr" ? "," : "."}${Math.round((all - s) * 10)}` : "");
}

/** "1920 × 1080" */
export const pixels = (w: number, h: number): string => (w && h ? `${w} × ${h}` : "");

/** A number with at most `digits` decimals in the language's way: "29,97", "30". */
export function number(n: number, lang: Lang, digits = 2): string {
  return local(String(Number(n.toFixed(digits))), lang);
}

/** The last part of a path ("C:\\a\\b.json" → "b.json"). */
export function baseName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

/** The end of a long path, so that the folder's own name stays in sight: "…\\Fotoğraflar\\Tatil". */
export function shortPath(path: string, max = 38): string {
  if (path.length <= max) return path;
  const parts = path.split(/[\\/]/).filter(Boolean);
  let out = parts.pop() ?? "";
  while (parts.length && out.length + parts[parts.length - 1].length + 3 <= max) out = `${parts.pop()}\\${out}`;
  return `…\\${out}`;
}

/** "3,5 sn" / "3.5 s" */
export const seconds = (n: number, lang: Lang): string => `${number(n, lang, 1)} ${lang === "tr" ? "sn" : "s"}`;

/** "%125" / "125%" */
export const zoomText = (scale: number, lang: Lang): string => pctText(Math.max(1, Math.round(scale * 100)), lang);
/** What stands over the picture while zooming: fitted and filled have a name, every other size is a percentage. */
export const placeText = (v: { scale: number; place: "fit" | "fill" | "free" }, lang: Lang): string => (v.place === "free" ? zoomText(v.scale, lang) : t(lang, v.place));

const locale = (lang: Lang) => (lang === "tr" ? "tr-TR" : "en-GB");

/** "24 Aralık 2026 Perşembe, 01:20" */
export function dateLong(ms: number, lang: Lang): string {
  const d = new Date(ms);
  return `${d.toLocaleDateString(locale(lang), { day: "numeric", month: "long", year: "numeric", weekday: "long" })}, ${d.toLocaleTimeString(locale(lang), { hour: "2-digit", minute: "2-digit" })}`;
}
/** The day as a heading: "Bugün", "Dün", "24 Aralık Perşembe", with the year when it is another one. */
export function dayText(ms: number, lang: Lang, now = Date.now()): string {
  const d = new Date(ms);
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const ago = Math.round((day(new Date(now)) - day(d)) / 86_400_000);
  if (ago === 0) return lang === "tr" ? "Bugün" : "Today";
  if (ago === 1) return lang === "tr" ? "Dün" : "Yesterday";
  const same = d.getFullYear() === new Date(now).getFullYear();
  return d.toLocaleDateString(locale(lang), { day: "numeric", month: "long", weekday: "long", ...(same ? {} : { year: "numeric" }) });
}
/** The camera's own time ("2026-07-01T12:34:56", no time zone): the moment as it was there. */
export function taken(text: string, lang: Lang): string {
  const ms = new Date(text).getTime();
  return Number.isFinite(ms) ? dateLong(ms, lang) : text;
}

/** "1/250 sn", "2,5 sn" */
export function exposure(s: number, lang: Lang): string {
  const u = lang === "tr" ? "sn" : "s";
  return s > 0 && s < 0.3 ? `1/${Math.round(1 / s)} ${u}` : `${number(s, lang, 1)} ${u}`;
}
/** "41,0082° K, 28,9784° D" */
export function place(lat: number, lon: number, lang: Lang): string {
  const [n, s, e, w] = lang === "tr" ? ["K", "G", "D", "B"] : ["N", "S", "E", "W"];
  return `${local(Math.abs(lat).toFixed(5), lang)}° ${lat < 0 ? s : n}, ${local(Math.abs(lon).toFixed(5), lang)}° ${lon < 0 ? w : e}`;
}
/** Bits a second: "24,5 Mb/sn", "192 kb/sn" */
export function bitrate(n: number, lang: Lang): string {
  const u = lang === "tr" ? "sn" : "s";
  return n >= 1e6 ? `${number(n / 1e6, lang, 1)} Mb/${u}` : `${Math.round(n / 1000)} kb/${u}`;
}
/** A value with its sign, as the edit panel writes it: "+12", "−3", "0". */
export const signed = (n: number, lang: Lang, digits = 0): string => (n > 0 ? "+" : n < 0 ? "−" : "") + number(Math.abs(n), lang, digits);

/** A long file name keeps its beginning and its end: "Kapadokya balon…sabahı 12.jpg". */
export function middle(name: string, max: number): string {
  if (name.length <= max) return name;
  const end = Math.max(8, Math.floor(max * 0.35));
  return `${name.slice(0, max - end - 1)}…${name.slice(-end)}`;
}
