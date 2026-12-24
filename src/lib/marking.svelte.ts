/** The pens: which one is in the hand, its colour and size, and the mark that is chosen. */
import { letterSize, lineWidth, restyled, textBox, TOOLS, type Tool } from "./markedit";
import type { Mark, Point } from "./marks";
import { store } from "./store.svelte";

let brush: CanvasRenderingContext2D | null | undefined;
/** The width of a line of letters at size 1. */
export function wide(line: string): number {
  if (brush === undefined) brush = typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");
  if (!brush) return line.length * 0.55;
  brush.font = '600 100px "Segoe UI"';
  return brush.measureText(line).width / 100;
}

class Marking {
  tool = $derived<Tool>((TOOLS.find((t) => t.tool === store.settings.mark_tool)?.tool ?? "arrow") as Tool);
  colour = $derived(/^#[0-9a-f]{6}$/i.test(String(store.settings.mark_colour)) ? String(store.settings.mark_colour) : "#ff3b30");
  level = $derived(Math.max(0, Math.min(3, (Number(store.settings.mark_size) || 2) - 1)));
  filled = $state(false);
  plate = $state(false);
  chosen = $state(-1);
  /** Letters that are being typed. */
  typing = $state.raw<{ at: Point; text: string; index: number } | null>(null);

  /** The picture as it is seen, in its own pixels. */
  size = $derived.by((): [number, number] => {
    const s = store.desk?.size ?? store.now?.full ?? [1, 1];
    return (store.desk?.start.rotation ?? 0) % 2 ? [s[1], s[0]] : [s[0], s[1]];
  });
  /** Pixels of the picture for one of the page. */
  k = $derived(store.view && store.view.w > 0 ? this.size[0] / store.view.w : 1);
  width = $derived(lineWidth(this.level, Math.max(...this.size), this.k));
  letters = $derived(letterSize(this.level, Math.max(...this.size), this.k));

  take(tool: Tool): void {
    this.put();
    this.chosen = -1;
    void store.set({ mark_tool: tool });
  }
  paint(colour: string): void {
    void store.set({ mark_colour: colour });
    this.#restyle({ colour });
  }
  thick(level: number): void {
    const l = Math.max(0, Math.min(3, level));
    void store.set({ mark_size: l + 1 });
    this.#restyle({ width: lineWidth(l, Math.max(...this.size), this.k), size: letterSize(l, Math.max(...this.size), this.k) });
  }
  #restyle(o: { colour?: string; width?: number; size?: number }): void {
    const m = store.marks[this.chosen];
    if (m) this.replace(this.chosen, restyled(m, o, wide));
  }
  replace(i: number, m: Mark, keep = true): void {
    store.setMarks(store.marks.map((x, n) => (n === i ? m : x)), keep);
  }
  remove(): void {
    if (this.chosen < 0) return;
    store.setMarks(store.marks.filter((_, n) => n !== this.chosen));
    this.chosen = -1;
  }
  clear(): void {
    this.typing = null;
    this.chosen = -1;
    if (store.marks.length) store.setMarks([]);
  }

  /** The typed letters go onto the picture. */
  put(): void {
    const t = this.typing;
    if (!t) return;
    this.typing = null;
    const text = t.text.replace(/\s+$/, "");
    const old = store.marks[t.index];
    if (!text.trim()) {
      if (old) store.setMarks(store.marks.filter((_, n) => n !== t.index));
      return;
    }
    const size = old?.tool === "text" ? old.size : this.letters;
    const m: Mark = { tool: "text", x: t.at[0], y: t.at[1], text, size, colour: old?.tool === "text" ? old.colour : this.colour, ...(this.plate || (old?.tool === "text" && old.plate) ? { plate: textBox(text, size, wide) } : {}) };
    if (old) this.replace(t.index, m);
    else store.setMarks([...store.marks, m]);
  }

  /** A key while the pens are out; false: not one of theirs. */
  key(e: KeyboardEvent): boolean {
    if (e.ctrlKey || e.altKey) return false;
    const k = e.key.toLowerCase();
    if (this.typing) return true;
    if (k === "delete" || k === "backspace") this.remove();
    else if (k === "escape" && this.chosen >= 0) this.chosen = -1;
    else if (/^[1-8]$/.test(k)) this.paint(["#ff3b30", "#ff9500", "#ffcc00", "#34c759", "#007aff", "#af52de", "#ffffff", "#000000"][Number(k) - 1]);
    else if (k === "[" || k === "-") this.thick(this.level - 1);
    else if (k === "]" || k === "+" || k === "=") this.thick(this.level + 1);
    else {
      const t = TOOLS.find((x) => x.key === k);
      if (!t || e.shiftKey) return false;
      this.take(t.tool);
    }
    return true;
  }
}
export const marking = new Marking();
