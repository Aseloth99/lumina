<script lang="ts">
  /** Where the film is; hovering shows the picture of that moment. */
  import { clock } from "./format";
  import { picture } from "./backend";
  import { store } from "./store.svelte";
  import { frame } from "./tip.svelte";
  import type { Film } from "./api";

  let { film }: { film: Film } = $props();
  let bar = $state<HTMLElement>();
  /** Where the handle is held, and for a moment after it was let go. */
  let drag = $state<number | null>(null);
  let held = false;
  let hover = $state<{ at: number; x: number; y: number } | null>(null);
  let shot = $state("");
  const long = $derived(Math.max(film.length, 0.001));
  const at = $derived(drag ?? store.time);
  const share = $derived(Math.min(1, Math.max(0, at / long)));
  const chapters = $derived((film.chapters ?? []).filter((c) => c.at > 0.5 && c.at < long - 0.5));
  const chapter = $derived.by(() => {
    if (!hover) return "";
    const all = film.chapters ?? [];
    for (let i = all.length - 1; i >= 0; i--) if (all[i].at <= hover.at) return all[i].title ?? "";
    return "";
  });

  let want = "";
  let busy = false;
  let rest: ReturnType<typeof setTimeout> | undefined;
  let still: ReturnType<typeof setTimeout> | undefined;
  let letGo: ReturnType<typeof setTimeout> | undefined;
  /** One picture at a time, always the newest wish; the exact one when the pointer rests. */
  async function peep() {
    if (busy || !want) return;
    busy = true;
    const mine = want;
    want = "";
    try {
      const r = await fetch(picture(mine));
      if (r.ok) {
        const url = URL.createObjectURL(await r.blob());
        if (shot) URL.revokeObjectURL(shot);
        if (hover) shot = url;
        else URL.revokeObjectURL(url);
      }
    } catch {
      /* no picture, only the time */
    } finally {
      busy = false;
      if (want) void peep();
    }
  }
  function ask(t: number) {
    if (film.live || film.soundOnly) return;
    want = `/peep?at=${t.toFixed(2)}&exact=0`;
    void peep();
    clearTimeout(rest);
    rest = setTimeout(() => {
      want = `/peep?at=${t.toFixed(3)}&exact=1`;
      void peep();
    }, 40);
  }
  function timeAt(e: PointerEvent): number {
    const r = bar!.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * film.length;
  }
  /** The small picture goes with the pointer, held or not. */
  function show(e: PointerEvent, t: number) {
    const r = bar!.getBoundingClientRect();
    hover = { at: t, x: Math.min(r.right, Math.max(r.left, e.clientX)), y: r.top };
    ask(t);
  }
  /** The film follows the handle from key frame to key frame; when the handle rests, it finds the very frame. */
  function pull(t: number) {
    drag = t;
    void store.filmDo("drag", t);
    clearTimeout(still);
    still = setTimeout(() => void store.filmDo("rest", t), 120);
  }
  function move(e: PointerEvent) {
    // let go where nobody told us
    if (held && !(e.buttons & 1)) up(e);
    const t = timeAt(e);
    show(e, t);
    if (held && t !== drag) pull(t);
  }
  function down(e: PointerEvent) {
    if (e.button) return;
    bar!.setPointerCapture(e.pointerId);
    clearTimeout(letGo);
    held = true;
    const t = timeAt(e);
    show(e, t);
    pull(t);
  }
  function up(e: PointerEvent) {
    if (!held) return;
    held = false;
    clearTimeout(still);
    // (a gesture that is taken away has no place of its own: it stays where the handle was)
    const t = e.type === "pointerup" ? timeAt(e) : (drag ?? store.time);
    void store.filmDo("seek", t);
    store.time = t;
    // the player needs a moment: until then the handle must not jump back
    drag = t;
    letGo = setTimeout(() => (drag = null), 180);
  }
  function out() {
    if (held) return;
    hover = null;
    clearTimeout(rest);
    want = "";
    if (shot) URL.revokeObjectURL(shot);
    shot = "";
  }
  function key(e: KeyboardEvent) {
    const by = e.key === "ArrowRight" ? 5 : e.key === "ArrowLeft" ? -5 : 0;
    if (!by) return;
    e.preventDefault();
    e.stopPropagation();
    store.seekBy(by);
  }
  const edge = $derived(hover ? Math.min(frame().right - 116, Math.max(frame().left + 116, hover.x)) : 0);
</script>

<div
  class={["seek", { drag: drag !== null }]}
  bind:this={bar}
  role="slider"
  tabindex="-1"
  aria-label={store.text("play")}
  aria-valuemin="0"
  aria-valuemax={Math.round(film.length)}
  aria-valuenow={Math.round(at)}
  aria-valuetext={clock(at)}
  onpointermove={move}
  onpointerdown={down}
  onpointerup={up}
  onpointercancel={up}
  onlostpointercapture={up}
  onpointerleave={out}
  onkeydown={key}
>
  <div class="groove">
    {#if film.a !== null}<span class="ab" style:left="{(film.a / long) * 100}%" style:right="{100 - ((film.b ?? film.length) / long) * 100}%"></span>{/if}
    {#if hover}<span class="ghost" style:width="{(hover.at / long) * 100}%"></span>{/if}
    <span class="done" style:width="{share * 100}%"></span>
    {#each chapters as c, i (i)}<i class="tick" style:left="{(c.at / long) * 100}%"></i>{/each}
  </div>
  <span class="knob" style:left="{share * 100}%"></span>
</div>

{#if hover}
  <div class="peep" style:left="{edge}px" style:top="{hover.y - 10}px">
    {#if shot}<img src={shot} alt="" />{/if}
    <span class="num">{#if chapter}<b>{chapter}</b> {/if}{clock(hover.at)}</span>
  </div>
{/if}

<style>
  .seek {
    position: relative;
    flex: 1;
    min-width: 60px;
    height: 20px;
    display: flex;
    align-items: center;
    cursor: pointer;
    touch-action: none;
    outline: none;
  }
  .groove {
    position: relative;
    width: 100%;
    height: 4px;
    border-radius: 3px;
    background: color-mix(in srgb, var(--text) 22%, transparent);
    transition: height 0.14s;
    overflow: hidden;
  }
  .seek:hover .groove,
  .seek.drag .groove {
    height: 7px;
    border-radius: 4px;
  }
  .groove span {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0;
  }
  .done {
    background: var(--accent);
    border-radius: inherit;
  }
  .ghost {
    background: color-mix(in srgb, var(--text) 22%, transparent);
  }
  .groove .ab {
    background: color-mix(in srgb, var(--accent) 38%, transparent);
  }
  .tick {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 2px;
    margin-left: -1px;
    background: color-mix(in srgb, var(--bg) 80%, transparent);
  }
  .knob {
    position: absolute;
    top: 50%;
    width: 14px;
    height: 14px;
    margin: -7px 0 0 -7px;
    border-radius: 50%;
    background: #fff;
    box-shadow:
      0 1px 4px rgba(0, 0, 0, 0.45),
      inset 0 0 0 3.5px var(--accent);
    transform: scale(0.72);
    transition: transform 0.15s cubic-bezier(0.3, 1.6, 0.5, 1);
    pointer-events: none;
  }
  .seek:hover .knob,
  .seek.drag .knob {
    transform: scale(1.08);
  }
  .peep {
    position: fixed;
    z-index: 48;
    transform: translate(-50%, -100%);
    padding: 4px;
    border-radius: 12px;
    background: rgba(18, 18, 18, 0.93);
    color: #fff;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
    text-align: center;
    font-size: 12px;
    font-weight: 600;
    pointer-events: none;
    animation: appear 0.12s;
  }
  .peep img {
    display: block;
    max-width: 212px;
    max-height: 132px;
    border-radius: 9px;
    margin-bottom: 3px;
  }
  .peep span {
    display: block;
    padding: 1px 8px 2px;
    max-width: 212px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .peep b {
    font-weight: 500;
    opacity: 0.8;
  }
</style>
