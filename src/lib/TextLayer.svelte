<script lang="ts">
  /** The words Windows found in the picture, where they are: drag over them and copy, or copy all. */
  import Icon from "./Icon.svelte";
  import { store } from "./store.svelte";
  import { tr } from "./tr";
  const v = $derived(store.view);
  const w = $derived(store.words!);
  const all = $derived(w.lines.flatMap((l, line) => l.words.map((x) => ({ ...x, line, h: Math.max(x.h, l.h * 0.6) }))));
  let from = $state(-1);
  let to = $state(-1);
  let on = false;
  const range = $derived(from < 0 ? null : [Math.min(from, to), Math.max(from, to)]);
  const picked = $derived.by(() => {
    if (!range) return "";
    let s = "";
    for (let i = range[0]; i <= range[1]; i++) s += (i > range[0] ? (all[i].line !== all[i - 1].line ? "\n" : " ") : "") + all[i].text;
    return s;
  });
  /** The word at the pointer, or the nearest one. */
  function near(e: PointerEvent): number {
    const [x, y] = [((e.clientX - v!.x) / v!.w) * w.w, ((e.clientY - v!.y) / v!.h) * w.h];
    let best = { d: Infinity, i: -1 };
    all.forEach((a, i) => {
      const dx = Math.max(a.x - x, 0, x - a.x - a.w);
      const dy = Math.max(a.y - y, 0, y - a.y - a.h);
      const d = dx + dy * 4;
      if (d < best.d) best = { d, i };
    });
    return best.i;
  }
  function down(e: PointerEvent) {
    if (e.button || !v) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    from = to = near(e);
    on = true;
  }
  const copy = () => void store.copy("text", null, picked || w.text);
</script>

<svelte:window
  onkeydowncapture={(e) => {
    if (store.dialog || store.sheet || (e.target as HTMLElement).matches?.("input, textarea")) return;
    if (e.ctrlKey && e.key.toLowerCase() === "c") (e.preventDefault(), e.stopPropagation(), copy());
    else if (e.ctrlKey && e.key.toLowerCase() === "a") (e.preventDefault(), e.stopPropagation(), ([from, to] = [0, all.length - 1]));
  }}
/>

{#if v}
  <div class="layer" role="presentation" style:left="{v.x}px" style:top="{v.y}px" style:width="{v.w}px" style:height="{v.h}px" onpointerdown={down} onpointermove={(e) => on && (to = near(e))} onpointerup={() => (on = false)} ondblclick={() => {
    const l = all[from]?.line;
    [from, to] = [all.findIndex((a) => a.line === l), all.findLastIndex((a) => a.line === l)];
  }}>
    {#each all as a, i (i)}
      <span class={{ in: range && i >= range[0] && i <= range[1] }} style="left:{(a.x / w.w) * 100}%;top:{(a.y / w.h) * 100}%;width:{(a.w / w.w) * 100}%;height:{(a.h / w.h) * 100}%;transform:rotate({w.angle ?? 0}deg);animation-delay:{Math.min(i, 60) * 6}ms"></span>
    {/each}
  </div>
{/if}
<div class="tools">
  <Icon name="text" size={16} />
  <span>{picked ? picked.split("\n")[0].slice(0, 46) : tr("readHint")}</span>
  <button class="btn sm primary" onclick={copy}><Icon name="copy" size={14} />{tr(picked ? "copyMenu" : "copyAll")}</button>
  <button class="tool" aria-label={tr("close")} onclick={() => (store.words = null)}><Icon name="x" size={15} /></button>
</div>

<style>
  .layer {
    position: fixed;
    z-index: 5;
    cursor: text;
    touch-action: none;
  }
  .layer span {
    position: absolute;
    border-radius: 3px;
    background: color-mix(in srgb, var(--accent) 24%, transparent);
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent) 60%, transparent);
    animation: appear 0.3s backwards;
  }
  .layer span.in {
    background: color-mix(in srgb, var(--accent) 58%, transparent);
  }
  .tools {
    position: fixed;
    z-index: 21;
    left: 50%;
    top: 62px;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    gap: 10px;
    max-width: calc(100vw - 60px);
    padding: 6px 7px 6px 14px;
    border-radius: 15px;
    background: var(--pop);
    box-shadow: var(--pop-shadow);
    font-size: 12.5px;
    animation: rise 0.22s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  .tools > span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
