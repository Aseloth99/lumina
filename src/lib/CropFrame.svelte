<script lang="ts">
  /** The frame over the picture: what is outside of it goes away. */
  import { aspect, dragged, moved, WHOLE, type Frame, type Handle } from "./crop";
  import { store } from "./store.svelte";
  import { ui } from "./ui.svelte";
  const HANDLES: Handle[] = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
  const v = $derived(store.view);
  const c = $derived(store.crop!);
  const f = $derived(c.frame);
  /** The picture's size as it lies there now. */
  const size = $derived.by((): [number, number] => {
    const s = store.desk?.size ?? store.now?.full ?? [v?.w ?? 1, v?.h ?? 1];
    return store.adjust.rotation % 2 ? [s[1], s[0]] : [s[0], s[1]];
  });
  /** The ratio in shares of the picture. */
  const k = $derived.by(() => {
    const a = aspect(c.ratio, size[0], size[1]);
    return a === null ? null : (a * size[1]) / size[0];
  });
  let drag: { how: Handle | "move" | "new"; x: number; y: number; from: Frame } | null = null;
  let live = $state(false);
  const at = (e: PointerEvent): [number, number] => [(e.clientX - v!.x) / v!.w, (e.clientY - v!.y) / v!.h];

  function down(e: PointerEvent, how: Handle | "move") {
    if (e.button || !v) return;
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const [x, y] = at(e);
    drag = { how, x, y, from: f };
    live = true;
  }
  function move(e: PointerEvent) {
    if (!drag || !v) return;
    const [x, y] = at(e);
    const [dx, dy] = [x - drag.x, y - drag.y];
    let next: Frame;
    if (drag.how === "move") next = moved(drag.from, dx, dy);
    else {
      const g = drag.from;
      const h = drag.how as Handle;
      // the handle keeps its distance from the pointer
      const px = h.includes("w") ? g[0] + dx : h.includes("e") ? g[2] + dx : x;
      const py = h.includes("n") ? g[1] + dy : h.includes("s") ? g[3] + dy : y;
      next = dragged(g, h, px, py, k);
    }
    store.crop = { ...c, frame: next };
  }
  function up() {
    drag = null;
    live = false;
  }
  const px = $derived(v ? { x: v.x + f[0] * v.w, y: v.y + f[1] * v.h, w: (f[2] - f[0]) * v.w, h: (f[3] - f[1]) * v.h } : null);
</script>

{#if v && px}
  <svg class="dim" width={ui.w} height={ui.h} aria-hidden="true">
    <path fill-rule="evenodd" d="M{v.x} {v.y}h{v.w}v{v.h}h{-v.w}Z M{px.x} {px.y}h{px.w}v{px.h}h{-px.w}Z" />
  </svg>
  <div class={["frame", { live }]} role="presentation" style:left="{px.x}px" style:top="{px.y}px" style:width="{px.w}px" style:height="{px.h}px" onpointerdown={(e) => down(e, "move")} onpointermove={move} onpointerup={up} onpointercancel={up} ondblclick={() => (store.crop = { ...c, frame: WHOLE })}>
    <i class="v" style:left="33.33%"></i><i class="v" style:left="66.66%"></i><i class="h" style:top="33.33%"></i><i class="h" style:top="66.66%"></i>
    <span class="num">{Math.max(1, Math.round((f[2] - f[0]) * size[0]))} × {Math.max(1, Math.round((f[3] - f[1]) * size[1]))}</span>
    {#each HANDLES as h (h)}
      <b class={["hd", h, { side: h.length === 1 }]} role="presentation" onpointerdown={(e) => down(e, h)} onpointermove={move} onpointerup={up} onpointercancel={up}></b>
    {/each}
  </div>
{/if}

<style>
  .dim {
    position: fixed;
    inset: 0;
    z-index: 5;
    pointer-events: none;
    fill: rgba(0, 0, 0, 0.58);
  }
  .frame {
    position: fixed;
    z-index: 6;
    cursor: move;
    touch-action: none;
    box-shadow:
      0 0 0 1px rgba(255, 255, 255, 0.95),
      0 0 0 2px rgba(0, 0, 0, 0.35);
  }
  .frame i {
    position: absolute;
    background: rgba(255, 255, 255, 0.42);
    opacity: 0;
    transition: opacity 0.2s;
    pointer-events: none;
  }
  .live i {
    opacity: 1;
  }
  .v {
    top: 0;
    bottom: 0;
    width: 1px;
  }
  .h {
    left: 0;
    right: 0;
    height: 1px;
  }
  .frame span {
    position: absolute;
    left: 50%;
    top: 10px;
    transform: translateX(-50%);
    padding: 3px 9px;
    border-radius: 9px;
    background: rgba(0, 0, 0, 0.66);
    color: #fff;
    font-size: 11.5px;
    font-weight: 600;
    white-space: nowrap;
    opacity: 0;
    transition: opacity 0.2s;
    pointer-events: none;
  }
  .frame.live span,
  .frame:hover span {
    opacity: 1;
  }
  .hd {
    position: absolute;
    width: 30px;
    height: 30px;
    margin: -15px;
    display: grid;
    place-items: center;
    touch-action: none;
  }
  .hd::before {
    content: "";
    width: 13px;
    height: 13px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 1px 5px rgba(0, 0, 0, 0.6);
    transition: transform 0.15s cubic-bezier(0.3, 1.7, 0.5, 1);
  }
  .hd:hover::before {
    transform: scale(1.3);
  }
  .n,
  .nw,
  .ne {
    top: 0;
  }
  .s,
  .sw,
  .se {
    top: 100%;
  }
  .e,
  .w {
    top: 50%;
  }
  .n,
  .s {
    left: 50%;
    cursor: ns-resize;
  }
  .w,
  .nw,
  .sw {
    left: 0;
  }
  .e,
  .ne,
  .se {
    left: 100%;
  }
  .e,
  .w {
    cursor: ew-resize;
  }
  .nw,
  .se {
    cursor: nwse-resize;
  }
  .ne,
  .sw {
    cursor: nesw-resize;
  }
  .n::before,
  .s::before {
    width: 24px;
    height: 6px;
    border-radius: 3px;
  }
  .e::before,
  .w::before {
    width: 6px;
    height: 24px;
    border-radius: 3px;
  }
</style>
