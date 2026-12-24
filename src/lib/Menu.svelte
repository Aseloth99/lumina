<script lang="ts">
  /** The app's menus: opaque, over everything, with sub-menus beside them. Arrow keys, letters and Enter work as in Windows. */
  import { onMount, tick } from "svelte";
  import Icon from "./Icon.svelte";
  import Self from "./Menu.svelte";
  import type { MenuItem, MenuRow } from "./menus";
  import { frame } from "./tip.svelte";

  let {
    rows,
    x,
    y,
    from = null,
    sub = false,
    keyboard = false,
    onclose,
    onback,
  }: {
    rows: MenuRow[];
    x: number;
    y: number;
    /** The button it belongs to: it opens below or above that. A sub-menu: the row. */
    from?: DOMRect | null;
    sub?: boolean;
    keyboard?: boolean;
    onclose: () => void;
    onback?: () => void;
  } = $props();

  let box = $state<HTMLElement>();
  let place = $state<{ left: number; top: number; max: number; up: boolean } | null>(null);
  let at = $state(-1);
  let open = $state.raw<{ i: number; from: DOMRect; keyboard: boolean } | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const items = $derived(rows.map((r, i) => (r.kind === "item" ? i : -1)).filter((i) => i >= 0));
  const checks = $derived(rows.some((r) => r.kind === "item" && r.check !== undefined && !r.icon && !r.dot));

  onMount(() => {
    const f = frame();
    const b = box!.getBoundingClientRect();
    const room = f.height - 16;
    const h = Math.min(b.height, room);
    let [left, top, up] = [x, y, false];
    if (sub && from) {
      left = from.right - 2 + b.width > f.right - 6 ? from.left - b.width + 2 : from.right - 2;
      top = from.top - 6;
    } else if (from) {
      left = from.left + from.width / 2 - b.width / 2;
      up = from.bottom + 8 + h > f.bottom - 8;
      top = up ? from.top - 8 - h : from.bottom + 8;
    } else if (top + h > f.bottom - 8 && top - h > f.top + 8) {
      top -= h;
      up = true;
    }
    place = { left: Math.round(Math.max(f.left + 8, Math.min(left, f.right - b.width - 8))), top: Math.round(Math.max(f.top + 8, Math.min(top, f.bottom - h - 8))), max: room, up };
    void tick().then(() => {
      if (keyboard) focus(items[0]);
      else if (!sub) box?.focus();
    });
    return () => clearTimeout(timer);
  });

  function focus(i: number | undefined) {
    if (i === undefined) return;
    at = i;
    box?.querySelector<HTMLElement>(`:scope > .rows > [data-i="${i}"]`)?.focus();
  }
  function expand(i: number, el: HTMLElement, byKey = false) {
    const r = rows[i];
    if (r?.kind !== "item" || !r.rows || r.disabled) return void (open = null);
    if (open?.i !== i) open = { i, from: el.getBoundingClientRect(), keyboard: byKey };
  }
  function over(i: number, el: HTMLElement) {
    at = i;
    clearTimeout(timer);
    // a short wait, so that the way to an open sub-menu may cross other rows
    timer = setTimeout(() => expand(i, el), open ? 220 : 90);
  }
  function take(r: MenuItem, i: number, el: HTMLElement) {
    if (r.disabled) return;
    if (r.rows) return expand(i, el, false);
    if (!r.stays) onclose();
    r.act?.();
  }
  function key(e: KeyboardEvent) {
    if (open && !box?.querySelector(":scope > .rows")?.contains(document.activeElement)) return;
    const n = items.indexOf(at);
    const el = document.activeElement as HTMLElement;
    let done = true;
    if (e.key === "ArrowDown") focus(items[(n + 1) % items.length]);
    else if (e.key === "ArrowUp") focus(items[(n - 1 + items.length) % items.length] ?? items.at(-1));
    else if (e.key === "Home") focus(items[0]);
    else if (e.key === "End") focus(items.at(-1));
    else if (e.key === "ArrowRight" && at >= 0) expand(at, el, true);
    else if (e.key === "ArrowLeft" && sub) onback?.();
    else if (e.key === "Escape") (sub ? onback : onclose)?.();
    else if (e.key === "Tab") onclose();
    else if (e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.altKey) {
      const starts = items.filter((i) => (rows[i] as MenuItem).label.toLocaleLowerCase("tr").startsWith(e.key.toLocaleLowerCase("tr")));
      if (starts.length) focus(starts.find((i) => i > at) ?? starts[0]);
    } else done = e.key !== "Enter" && e.key !== " ";
    e.stopPropagation();
    if (done) e.preventDefault();
  }
</script>

{#if !sub}
  <!-- a click anywhere else ends the menu, and does nothing more -->
  <div class="cover" role="presentation" onmousedown={onclose} oncontextmenu={(e) => (e.preventDefault(), onclose())} onwheel={onclose}></div>
{/if}
<div class={["menu", { ready: place, up: place?.up }]} role="menu" tabindex="-1" bind:this={box} style:left="{place?.left ?? 0}px" style:top="{place?.top ?? 0}px" style:max-height={place ? `${place.max}px` : undefined} onkeydown={key}>
  <div class="rows">
    {#each rows as r, i (i)}
      {#if r.kind === "sep"}
        <div class="sep" role="separator"></div>
      {:else}
        <button
          class={["mi", { danger: r.danger, strong: r.strong, open: open?.i === i }]}
          role={r.check !== undefined ? "menuitemcheckbox" : "menuitem"}
          aria-checked={r.check}
          aria-haspopup={r.rows ? "menu" : undefined}
          aria-disabled={r.disabled}
          title={r.tip}
          data-i={i}
          tabindex="-1"
          onmouseenter={(e) => over(i, e.currentTarget)}
          onclick={(e) => take(r, i, e.currentTarget)}
        >
          {#if r.dot}<span class="dot" style:background={r.dot}></span>{:else if r.icon}<Icon name={r.icon} size={16} hued />{:else if checks}<span class="gap">{#if r.check}<Icon name="check" size={15} />{/if}</span>{/if}
          <span class="label">{r.label}</span>
          {#if r.check && (r.icon || r.dot)}<span class="check"><Icon name="check" size={15} /></span>{/if}
          {#if r.keys}<kbd>{r.keys}</kbd>{/if}
          {#if r.rows}<span class="chev"><Icon name="next" size={13} /></span>{/if}
        </button>
      {/if}
    {/each}
  </div>
</div>
{#if open}
  {const r = $derived(rows[open.i])}
  {#key open.i}
    {#if r?.kind === "item" && r.rows}
      <Self rows={r.rows} x={0} y={0} from={open.from} sub keyboard={open.keyboard} {onclose} onback={() => ((open = null), focus(at))} />
    {/if}
  {/key}
{/if}

<style>
  .cover {
    position: fixed;
    inset: 0;
    z-index: 70;
  }
  .menu {
    position: fixed;
    z-index: 71;
    min-width: 180px;
    max-width: 380px;
    padding: 6px;
    overflow: auto;
    border-radius: 14px;
    background: var(--pop);
    box-shadow: var(--pop-shadow);
    visibility: hidden;
    outline: none;
    transform-origin: 50% 0;
  }
  .menu.up {
    transform-origin: 50% 100%;
  }
  .menu.ready {
    visibility: visible;
    animation: pop 0.13s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  @keyframes pop {
    from {
      opacity: 0;
      transform: scale(0.96) translateY(-4px);
    }
  }
  .rows {
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .sep {
    height: 1px;
    margin: 4px 10px;
    background: color-mix(in srgb, var(--text) 13%, transparent);
  }
  .mi {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 31px;
    padding: 0 10px;
    border-radius: 9px;
    background: transparent;
    text-align: left;
    font-size: 13px;
    outline: none;
  }
  .mi:hover,
  .mi:focus-visible,
  .mi.open {
    background: color-mix(in srgb, var(--accent) 17%, transparent);
  }
  .mi[aria-disabled="true"] {
    opacity: 0.42;
    cursor: default;
    background: transparent;
  }
  .mi :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .mi:hover :global(svg),
  .mi:focus-visible :global(svg) {
    color: var(--accent-text);
  }
  .label {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding-right: 2px; /* the last letter may reach over its own width (Kaldır) */
  }
  .gap {
    width: 15px;
    display: grid;
  }
  .check {
    display: grid;
  }
  .check :global(svg),
  .gap :global(svg) {
    color: var(--accent-text);
  }
  .dot {
    width: 14px;
    height: 14px;
    border-radius: 50%;
    flex: none;
    box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.18);
  }
  kbd {
    font: inherit;
    font-size: 11.5px;
    color: var(--muted);
    padding-left: 14px;
    white-space: nowrap;
  }
  .chev {
    display: grid;
  }
  .strong {
    font-weight: 700;
    color: var(--accent-text);
  }
  .danger:hover,
  .danger:focus-visible {
    background: color-mix(in srgb, var(--bad) 17%, transparent);
  }
  .danger:hover :global(svg),
  .danger:focus-visible :global(svg) {
    color: var(--bad-text);
  }
</style>
