/** What the parts of the window tell each other: sizes, the bars in full screen, menus. */
import { settle } from "./stage.svelte";
import { store } from "./store.svelte";
import type { MenuRow } from "./menus";

class Ui {
  w = $state(1200);
  h = $state(800);
  /** Of the dock and of the tool bar for marks, measured. */
  dockH = $state(60);
  marksH = $state(0);
  /** Full screen: the bars and the pointer hide when the mouse rests. */
  bars = $state(true);
  overBar = $state(0);
  #timer: ReturnType<typeof setTimeout> | undefined;

  readonly wide = 320;
  side = $derived(store.details || store.editing);
  docked = $derived(!!store.state && (store.state.max || store.full));
  margin = $derived(this.docked ? 0 : 10);
  hidden = $derived(store.full && !this.bars && !store.menu && !store.dialog && !store.sheet && !store.gallery && !store.desk && !!store.now);

  /** The mouse moved or a key opened something. */
  wake(): void {
    if (!this.bars) {
      this.bars = true;
      settle();
    }
    clearTimeout(this.#timer);
    if (store.full) this.#timer = setTimeout(() => this.#rest(), store.slide.on ? 2000 : 3500);
  }
  #rest(): void {
    if (this.overBar > 0 || store.menu) return void (this.#timer = setTimeout(() => this.#rest(), 3000));
    this.bars = false;
    settle();
  }
  /** A slideshow begins with nothing over the picture. */
  hush(): void {
    clearTimeout(this.#timer);
    this.bars = false;
    settle();
  }

  menu(rows: MenuRow[], at: { clientX: number; clientY: number } | HTMLElement): void {
    if (!rows.length) return;
    store.menu = at instanceof HTMLElement ? { x: 0, y: 0, rows, from: at.getBoundingClientRect(), compact: false } : { x: at.clientX, y: at.clientY, rows, from: null, compact: false };
  }
}
export const ui = new Ui();
