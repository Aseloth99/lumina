<script lang="ts">
  /** Every file of the list as tiles, a day at a time. Only what is in sight exists on the page. */
  import { onMount, tick } from "svelte";
  import Icon from "./Icon.svelte";
  import Thumb from "./Thumb.svelte";
  import { galleryNow } from "./actions";
  import { dayText, size } from "./format";
  import { choose, grid, nameOf, pathOf, visible } from "./gallery";
  import { galleryRows } from "./menus";
  import { pane } from "./stage.svelte";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr, trf } from "./tr";
  import { ui } from "./ui.svelte";

  let view = $state<HTMLElement>();
  let width = $state(900);
  let height = $state(600);
  let top = $state(0);
  const rows = $derived(store.list.rows);
  const inner = $derived(Math.max(100, width - 32));
  const g = $derived(grid(rows, inner, Number(store.settings.gallery_thumb) || 160, !!store.settings.gallery_group));
  const seen = $derived(visible(g, top - 300, top + height + 300));
  const heads = $derived(g.heads.filter((h) => h.y > top - 340 && h.y < top + height + 300));
  const total = $derived(store.chosenRows.reduce((n, r) => n + r[2], 0));
  /** Tiles come in one after the other only when the gallery opens. */
  let fresh = $state(true);

  $effect(() => {
    galleryNow.grid = g;
    galleryNow.page = height;
  });
  // the tile the keys stand on stays in sight
  $effect(() => {
    const t = g.tiles[store.cursor];
    if (!t || !view) return;
    if (t.y - 46 < view.scrollTop) view.scrollTop = Math.max(0, t.y - 46);
    else if (t.y + g.side + 14 > view.scrollTop + height) view.scrollTop = t.y + g.side + 14 - height;
  });
  onMount(() => {
    void tick().then(() => {
      const t = g.tiles[store.cursor];
      if (t && view) view.scrollTop = Math.max(0, t.y - height / 2 + g.side / 2);
    });
    const timer = setTimeout(() => (fresh = false), 700);
    return () => {
      clearTimeout(timer);
      galleryNow.grid = null;
    };
  });

  const paths = () => rows.map((r) => pathOf(r, store.list.folder));
  function pick(i: number, e: MouseEvent) {
    const p = pathOf(rows[i], store.list.folder);
    store.chosen = choose(store.chosen, e.shiftKey ? paths() : [], store.anchor, p, e.ctrlKey, e.shiftKey);
    if (!e.shiftKey) store.anchor = p;
    store.cursor = i;
  }
  let down: { i: number; x: number; y: number; late: boolean } | null = null;
  function press(i: number, e: PointerEvent) {
    if (e.button !== 0) return;
    const inside = store.chosen.has(pathOf(rows[i], store.list.folder)) && !e.ctrlKey && !e.shiftKey;
    // several are chosen and one of them is pressed: that may become a drag of all of them
    down = { i, x: e.clientX, y: e.clientY, late: inside };
    if (!inside) pick(i, e);
  }
  function drag(e: PointerEvent) {
    if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) < 7) return;
    down = null;
    void store.cmd("drag_out", { paths: [...store.chosen] });
  }
  function release(i: number, e: MouseEvent) {
    if (down?.late && down.i === i) pick(i, e);
    down = null;
  }
  function open(i: number) {
    store.cursor = i;
    store.toggleGallery(false);
  }
  function menu(i: number | null, e: MouseEvent) {
    e.preventDefault();
    e.stopPropagation();
    if (i === null) store.chosen = new Set();
    else if (!store.chosen.has(pathOf(rows[i], store.list.folder))) pick(i, e);
    ui.menu(galleryRows(), e);
  }
  function wheel(e: WheelEvent) {
    if (!e.ctrlKey) return;
    e.preventDefault();
    const now = Number(store.settings.gallery_thumb) || 160;
    void store.set({ gallery_thumb: Math.round(Math.max(96, Math.min(280, now * (e.deltaY < 0 ? 1.12 : 1 / 1.12)))) });
  }
</script>

<svelte:window onpointerup={() => (down = null)} />

<div class="gallery" {@attach pane(ui.docked ? 0 : 14)}>
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div
    class="scroll"
    bind:this={view}
    bind:clientWidth={width}
    bind:clientHeight={height}
    onscroll={() => (top = view!.scrollTop)}
    onwheel={wheel}
    oncontextmenu={(e) => menu(null, e)}
    onmousedown={(e) => e.target === e.currentTarget && (store.chosen = new Set())}
    role="listbox"
    aria-multiselectable="true"
    aria-label={tr("gallery")}
    tabindex="-1"
  >
    {#if !rows.length}
      <div class="empty">
        <Icon name={store.settings.favorites_only ? "star" : "image"} size={40} />
        <p>{tr(store.settings.favorites_only ? "noStarsHere" : "galleryEmpty")}</p>
        {#if store.settings.favorites_only}<button class="btn" onclick={() => store.set({ favorites_only: false })}>{tr("showAll")}</button>{/if}
      </div>
    {/if}
    <div class="field-of-tiles" role="presentation" style:height="{g.height + 20}px" onmousedown={(e) => e.target === e.currentTarget && (store.chosen = new Set())}>
      {#each heads as h (h.from)}
        <div class="head" style:top="{h.y}px"><b>{dayText(h.day, store.lang)}</b><span>{trf("filesN", { n: h.to - h.from })}</span></div>
      {/each}
      {#each g.tiles.slice(seen[0], seen[1]) as t, k (rows[t.i][0])}
        {const r = $derived(rows[t.i])}
        {const p = $derived(pathOf(r, store.list.folder))}
        <button
          class={["tile", { chosen: store.chosen.has(p), cursor: store.cursor === t.i, now: store.state?.index === t.i, fresh }]}
          style="left:{t.x}px;top:{t.y}px;width:{g.side}px;height:{g.side}px;{fresh ? `animation-delay:${Math.min(k, 40) * 9}ms` : ''}"
          role="option"
          aria-selected={store.chosen.has(p)}
          aria-label={nameOf(r)}
          tabindex="-1"
          onpointerdown={(e) => press(t.i, e)}
          onpointermove={drag}
          onclick={(e) => release(t.i, e)}
          ondblclick={() => open(t.i)}
          oncontextmenu={(e) => menu(t.i, e)}
        >
          <Thumb row={r} path={p} />
          <span class="nm">{nameOf(r)}</span>
          <i class="tick"><Icon name="check" size={13} /></i>
        </button>
      {/each}
    </div>
  </div>

  <div class="foot">
    <span class="num">{store.chosen.size > 1 ? `${trf("chosenN", { n: store.chosen.size })} · ${size(total, store.lang)}` : trf("filesN", { n: rows.length })}</span>
    {#if store.chosen.size === 1 && store.chosenRows[0]}<span class="sel">{nameOf(store.chosenRows[0])} · {size(store.chosenRows[0][2], store.lang)}</span>{/if}
    <span class="grow"></span>
    <button class={["tool", { on: store.settings.favorites_only }]} aria-label={tr("onlyStars")} aria-pressed={!!store.settings.favorites_only} onclick={() => store.set({ favorites_only: !store.settings.favorites_only })} {@attach tip(() => tr("onlyStars"))}><Icon name="star" size={17} /></button>
    <button class={["tool", { on: store.settings.gallery_group }]} aria-label={tr("groupByDay")} aria-pressed={!!store.settings.gallery_group} onclick={() => store.set({ gallery_group: !store.settings.gallery_group })} {@attach tip(() => tr("groupByDay"))}><Icon name="calendar" size={17} /></button>
    <label class="sizer"><Icon name="image" size={12} /><input type="range" min="96" max="280" step="4" aria-label={tr("tileSize")} value={store.settings.gallery_thumb} style:--p="{((Number(store.settings.gallery_thumb) - 96) / 184) * 100}%" oninput={(e) => store.set({ gallery_thumb: Number(e.currentTarget.value) })} /><Icon name="image" size={18} /></label>
  </div>
</div>

<style>
  .gallery {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    padding-top: 46px;
    border-radius: inherit;
    background: var(--bg);
    animation: open 0.26s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  :global(:root[data-style="glass"]) .gallery {
    background: color-mix(in srgb, var(--bg) 34%, transparent);
  }
  @keyframes open {
    from {
      opacity: 0;
    }
  }
  .scroll {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    /* what scrolls away fades under the upper row */
    mask-image: linear-gradient(transparent, #000 12px);
    padding: 6px 8px 0 16px;
    outline: none;
    scrollbar-gutter: stable;
  }
  .field-of-tiles {
    position: relative;
  }
  .head {
    position: absolute;
    left: 2px;
    height: 38px;
    display: flex;
    align-items: center;
    gap: 9px;
    font-size: 13.5px;
  }
  .head span {
    font-size: 12px;
    color: var(--muted);
  }
  .tile {
    position: absolute;
    padding: 0;
    border-radius: 12px;
    background: color-mix(in srgb, var(--text) 9%, transparent);
    outline: none;
    transition:
      transform 0.18s cubic-bezier(0.3, 1.4, 0.5, 1),
      box-shadow 0.14s;
    contain: layout style;
  }
  .tile.fresh {
    animation: tile 0.34s cubic-bezier(0.2, 0.9, 0.3, 1) backwards;
  }
  @keyframes tile {
    from {
      opacity: 0;
      transform: scale(0.88) translateY(12px);
    }
  }
  .tile:hover {
    transform: scale(1.025);
    z-index: 1;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.34);
  }
  .tile.cursor {
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--text) 55%, transparent);
  }
  .tile.chosen {
    box-shadow: 0 0 0 3px var(--accent);
    transform: scale(0.965);
  }
  .tile.now::after {
    content: "";
    position: absolute;
    left: 50%;
    bottom: -5px;
    width: 18px;
    height: 3px;
    margin-left: -9px;
    border-radius: 2px;
    background: var(--accent);
  }
  .tick {
    position: absolute;
    left: 7px;
    top: 7px;
    width: 20px;
    height: 20px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    background: var(--accent-fill);
    color: var(--on-accent);
    transform: scale(0);
    transition: transform 0.2s cubic-bezier(0.3, 1.7, 0.5, 1);
  }
  .chosen .tick {
    transform: scale(1);
  }
  .nm {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    padding: 18px 8px 6px;
    border-radius: 0 0 12px 12px;
    background: linear-gradient(transparent, rgba(0, 0, 0, 0.72));
    color: #fff;
    font-size: 11px;
    text-align: right;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    opacity: 0;
    transition: opacity 0.14s;
  }
  .tile:hover .nm {
    opacity: 1;
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 6px;
    height: 44px;
    padding: 0 12px 0 18px;
    font-size: 12.5px;
    border-top: 1px solid color-mix(in srgb, var(--text) 9%, transparent);
  }
  .sel {
    color: var(--muted);
    margin-left: 10px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .grow {
    flex: 1;
  }
  .foot .tool {
    width: 32px;
    height: 30px;
  }
  .sizer {
    display: flex;
    align-items: center;
    gap: 7px;
    margin-left: 8px;
    color: var(--muted);
  }
  .sizer input {
    width: 110px;
    height: 20px;
    margin: 0;
    appearance: none;
    background: transparent;
    cursor: pointer;
    border-radius: 10px;
  }
  .sizer input::-webkit-slider-runnable-track {
    height: 5px;
    border-radius: 3px;
    background: linear-gradient(90deg, var(--accent) var(--p), color-mix(in srgb, var(--text) 18%, transparent) var(--p));
  }
  .sizer input::-webkit-slider-thumb {
    appearance: none;
    width: 14px;
    height: 14px;
    margin-top: -4.5px;
    border-radius: 50%;
    background: #fff;
    box-shadow:
      0 1px 4px rgba(0, 0, 0, 0.4),
      0 0 0 1px rgba(0, 0, 0, 0.12);
    transition: transform 0.12s;
  }
  .sizer input:hover::-webkit-slider-thumb {
    transform: scale(1.15);
  }
  .empty {
    position: absolute;
    inset: 80px 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 12px;
    color: var(--muted);
  }
</style>
