<script lang="ts">
  /** The marks over the picture, and the hand that draws them. The saved picture gets the same shapes (lib/marks.ts). */
  import { tick } from "svelte";
  import { bounds, boxOf, grips, markAt, nextNumber, reshaped, shifted, simplify, stepped, type Grip } from "./markedit";
  import { element, spots, type Mark, type Point } from "./marks";
  import { marking, wide } from "./marking.svelte";
  import { store } from "./store.svelte";
  import { tr } from "./tr";

  const v = $derived(store.view);
  const [W, H] = $derived(marking.size);
  let draft = $state.raw<Mark | null>(null);
  let start: Point | null = null;
  let held: { i: number; m: Mark; from: Point; grip: Grip["id"] | null; moved: boolean } | null = null;
  let area = $state<HTMLTextAreaElement>();
  const chosen = $derived(store.marks[marking.chosen] ?? null);
  const frameOf = $derived(chosen ? bounds(chosen, wide) : null);
  const k = $derived(marking.k);
  const shown = $derived(marking.typing && marking.typing.index >= 0 ? store.marks.filter((_, i) => i !== marking.typing!.index) : store.marks);
  const dark = $derived(spots([...shown, ...(draft ? [draft] : [])], W, H));

  const at = (e: PointerEvent): Point => [(e.clientX - v!.x) * k, (e.clientY - v!.y) * k];
  const clip = (p: Point): Point => [Math.min(W, Math.max(0, p[0])), Math.min(H, Math.max(0, p[1]))];

  async function type(p: Point, i = -1) {
    const m = store.marks[i];
    marking.typing = m?.tool === "text" ? { at: [m.x, m.y], text: m.text, index: i } : { at: p, text: "", index: -1 };
    await tick();
    area?.focus();
    area?.select();
  }

  function down(e: PointerEvent) {
    if (e.button || !v || !store.desk?.ready) return;
    if (marking.typing) return marking.put();
    const p = at(e);
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    const t = marking.tool;
    if (t === "select") {
      const i = markAt(store.marks, p, 7 * k, wide);
      marking.chosen = i;
      held = i >= 0 ? { i, m: store.marks[i], from: p, grip: null, moved: false } : null;
      return;
    }
    marking.chosen = -1;
    if (t === "text") {
      e.preventDefault();
      return void type([p[0], p[1] - marking.letters * 0.6]);
    }
    if (t === "number") return store.setMarks([...store.marks, { tool: "number", x: p[0], y: p[1], n: nextNumber(store.marks), size: marking.letters, colour: marking.colour }]);
    start = p;
    if (t === "pen" || t === "highlight") draft = { tool: t, points: [p], colour: marking.colour, width: marking.width * (t === "highlight" ? 3.5 : 1) };
  }
  function grab(e: PointerEvent, g: Grip) {
    e.stopPropagation();
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    held = { i: marking.chosen, m: store.marks[marking.chosen], from: at(e), grip: g.id, moved: false };
  }
  function move(e: PointerEvent) {
    if (!v) return;
    const p = at(e);
    if (held) {
      const [dx, dy] = [p[0] - held.from[0], p[1] - held.from[1]];
      if (!held.moved && Math.hypot(dx, dy) < 3 * k) return;
      // one step back undoes the whole movement
      if (!held.moved) store.marksPast = [...store.marksPast, store.marks];
      held.moved = true;
      store.marksFuture = [];
      marking.replace(held.i, held.grip ? reshaped(held.m, held.grip, p, e.shiftKey) : shifted(held.m, dx, dy), false);
      return;
    }
    if (!start) return;
    const t = marking.tool;
    const c = { colour: marking.colour, width: marking.width };
    if (draft && (draft.tool === "pen" || draft.tool === "highlight")) {
      const l = draft.points[draft.points.length - 1];
      const more = (e.getCoalescedEvents?.() ?? [e]).map(at).filter((q) => Math.hypot(q[0] - l[0], q[1] - l[1]) > k);
      if (more.length) draft = { ...draft, points: [...draft.points, ...more] };
    } else if (t === "line" || t === "arrow") draft = { tool: t, from: start, to: e.shiftKey ? stepped(start, p) : p, ...c };
    else if (t === "rect" || t === "ellipse") draft = { tool: t, ...boxOf(start, p, e.shiftKey), ...c, fill: marking.filled };
    else if (t === "spot" || t === "blur") {
      const b = boxOf(clip(start), clip(p), e.shiftKey);
      draft = { tool: t, ...b };
    }
  }
  function up() {
    held = null;
    if (!start) return;
    start = null;
    let m = draft;
    draft = null;
    if (!m) return;
    if (m.tool === "pen" || m.tool === "highlight") m = { ...m, points: simplify(m.points, 0.35 * k) };
    else {
      const b = bounds(m, wide);
      if (Math.max(b.w, b.h) < 4 * k) return;
    }
    store.setMarks([...store.marks, m]);
  }
  function twice(e: MouseEvent) {
    if (!v) return;
    const i = markAt(store.marks, [(e.clientX - v.x) * k, (e.clientY - v.y) * k], 7 * k, wide);
    if (store.marks[i]?.tool === "text") void type([0, 0], i);
  }
  function stop(e: PointerEvent) {
    if (e.type === "pointercancel") {
      draft = null;
      start = held = null;
    } else up();
  }
  const typed = $derived.by(() => {
    const t = marking.typing;
    if (!t || !v) return null;
    const old = store.marks[t.index];
    const size = (old?.tool === "text" ? old.size : marking.letters) / k;
    return { x: v.x + t.at[0] / k, y: v.y + t.at[1] / k, size, colour: old?.tool === "text" ? old.colour : marking.colour, lines: t.text.split("\n") };
  });
</script>

{#if v}
  <!-- strokes may begin a little outside of the picture -->
  <div
    class={["hand", marking.tool]}
    role="presentation"
    style:left="{v.x - 24}px"
    style:top="{v.y - 24}px"
    style:width="{v.w + 48}px"
    style:height="{v.h + 48}px"
    onpointerdown={down}
    onpointermove={move}
    onpointerup={stop}
    onpointercancel={stop}
    ondblclick={twice}
  >
    <svg viewBox="0 0 {W} {H}" style:width="{v.w}px" style:height="{v.h}px" preserveAspectRatio="none" aria-hidden="true">
      {#if dark}<g>{@html dark}</g>{/if}
      {#each shown as m, i (i)}{#if m.tool !== "blur" && m.tool !== "spot"}<g class="mark">{@html element(m)}</g>{/if}{/each}
      {#if draft}
        {#if draft.tool === "blur"}
          <rect class="ghost" x={draft.x} y={draft.y} width={draft.w} height={draft.h} rx={k * 2} style:stroke-width="{1.5 * k}px" stroke-dasharray="{5 * k} {4 * k}" />
        {:else}
          <g>{@html element(draft)}</g>
        {/if}
      {/if}
      {#if chosen && frameOf && marking.tool === "select"}
        <rect class="sel" x={frameOf.x - 5 * k} y={frameOf.y - 5 * k} width={frameOf.w + 10 * k} height={frameOf.h + 10 * k} rx={4 * k} style:stroke-width="{1.5 * k}px" stroke-dasharray="{4 * k} {3 * k}" />
        {#each grips(chosen) as g (g.id)}
          <circle class="grip" role="presentation" cx={g.at[0]} cy={g.at[1]} r={6 * k} style:stroke-width="{2 * k}px" onpointerdown={(e) => grab(e, g)} onpointermove={move} onpointerup={stop} />
        {/each}
      {/if}
    </svg>
  </div>
  {#if marking.typing && typed}
    <textarea
      bind:this={area}
      class="type"
      placeholder={tr("textHere")}
      value={marking.typing.text}
      rows={typed.lines.length}
      style:left="{typed.x}px"
      style:top="{typed.y}px"
      style:font-size="{typed.size}px"
      style:color={typed.colour}
      style:width="{Math.max(8, ...typed.lines.map((l) => wide(l) + 1)) * typed.size}px"
      oninput={(e) => (marking.typing = { ...marking.typing!, text: e.currentTarget.value })}
      onkeydown={(e) => {
        e.stopPropagation();
        if (e.key === "Escape") marking.typing = null;
        else if (e.key === "Enter" && !e.shiftKey) (e.preventDefault(), marking.put());
      }}
      onblur={() => marking.put()}
    ></textarea>
  {/if}
{/if}


<style>
  .hand {
    position: fixed;
    z-index: 5;
    padding: 24px;
    cursor: crosshair;
    touch-action: none;
  }
  .hand.select {
    cursor: default;
  }
  .hand.text {
    cursor: text;
  }
  svg {
    display: block;
    overflow: visible;
  }
  .mark {
    animation: appear 0.12s;
  }
  .ghost {
    fill: rgba(255, 255, 255, 0.16);
    stroke: #fff;
  }
  .sel {
    fill: none;
    stroke: var(--accent);
  }
  .grip {
    fill: #fff;
    stroke: var(--accent);
    cursor: grab;
  }
  .type {
    position: fixed;
    z-index: 7;
    padding: 0;
    border: 0;
    outline: 1.5px dashed color-mix(in srgb, var(--accent) 80%, transparent);
    outline-offset: 5px;
    border-radius: 2px;
    background: transparent;
    font-family: "Segoe UI";
    font-weight: 600;
    line-height: 1.25;
    resize: none;
    overflow: hidden;
    white-space: pre;
    caret-color: currentColor;
  }
  .type::placeholder {
    color: currentColor;
    opacity: 0.45;
  }
</style>
