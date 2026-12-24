<script lang="ts">
  /** In the dock's place while the pens are out. */
  import Icon from "./Icon.svelte";
  import { COLOURS, TOOLS } from "./markedit";
  import { marking } from "./marking.svelte";
  import type { Key } from "./i18n";
  import { pane } from "./stage.svelte";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr } from "./tr";
  import { ui } from "./ui.svelte";
  const off = $derived(!store.desk?.ready || !!store.desk?.saving);
  const t = $derived(marking.chosen >= 0 ? (store.marks[marking.chosen]?.tool ?? marking.tool) : marking.tool);
  const coloured = $derived(t !== "blur" && t !== "spot");
</script>

<div class="room">
  <div class="bar marks" bind:offsetHeight={ui.dockH} {@attach pane(18)}>
    <div class="grp">
      {#each TOOLS as x (x.tool)}
        <button class={["tool", { on: marking.tool === x.tool }]} disabled={off} aria-label={tr(x.name as Key)} aria-pressed={marking.tool === x.tool} onclick={() => marking.take(x.tool)} {@attach tip(() => `${tr(x.name as Key)} (${x.key.toUpperCase()})`)}><Icon name={x.icon} size={18} /></button>
      {/each}
    </div>
    <span class="divider"></span>
    <div class={["grp dots", { dimmed: !coloured }]}>
      {#each COLOURS as c, i (c)}
        <button class={["dot", { on: marking.colour === c }]} style:--c={c} disabled={off || !coloured} aria-label="{tr('colour')} {i + 1}" aria-pressed={marking.colour === c} onclick={() => marking.paint(c)}></button>
      {/each}
    </div>
    <div class={["grp sizes", { dimmed: !coloured }]}>
      {#each [0, 1, 2, 3] as l (l)}
        <button class={["size", { on: marking.level === l }]} disabled={off || !coloured} aria-label="{tr('thickness')} {l + 1}" aria-pressed={marking.level === l} onclick={() => marking.thick(l)}><i style:width="{5 + l * 3.5}px" style:height="{5 + l * 3.5}px"></i></button>
      {/each}
    </div>
    {#if t === "rect" || t === "ellipse"}<button class={["btn sm", { held: marking.filled }]} aria-pressed={marking.filled} onclick={() => (marking.filled = !marking.filled)}>{tr("filled")}</button>{/if}
    {#if t === "text"}<button class={["btn sm", { held: marking.plate }]} aria-pressed={marking.plate} onclick={() => (marking.plate = !marking.plate)}>{tr("plate")}</button>{/if}
    <span class="divider"></span>
    <div class="grp">
      <button class="tool" disabled={!store.marksPast.length || off} aria-label={tr("undo")} onclick={() => store.undoMark()} {@attach tip(() => `${tr("undo")} (Ctrl+Z)`)}><Icon name="undo" size={17} /></button>
      <button class="tool" disabled={!store.marksFuture.length || off} aria-label={tr("redo")} onclick={() => store.redoMark()} {@attach tip(() => `${tr("redo")} (Ctrl+Y)`)}><Icon name="redo" size={17} /></button>
      <button class="tool" disabled={!store.marks.length || off} aria-label={tr("clearAll")} onclick={() => (marking.chosen >= 0 ? marking.remove() : marking.clear())} {@attach tip(() => tr("clearAll"))}><Icon name="trash" size={17} /></button>
      <button class="tool" disabled={!store.marks.length || off} aria-label={tr("copyTheImage")} onclick={() => store.cmd("copy_marked", { marks: store.marks }).then((r) => r !== undefined && store.say("success", "copiedImage"))} {@attach tip(() => `${tr("copyTheImage")} (Ctrl+C)`)}><Icon name="copy" size={17} /></button>
    </div>
    <span class="divider"></span>
    <button class="btn sm" onclick={() => store.leave(() => {})}>{tr("doneMarks")}</button>
    <button class="btn sm primary" disabled={!store.marks.length || off} onclick={() => (marking.put(), store.saveWork(false))}>{tr(store.desk?.saving ? "saving" : "saveCopy")}</button>
  </div>
</div>

<style>
  .room {
    display: flex;
    justify-content: center;
    pointer-events: none;
  }
  .marks {
    pointer-events: auto;
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    align-items: center;
    gap: 5px 8px;
    max-width: 100%;
    padding: 7px 12px;
    animation: rise 0.22s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  .grp {
    display: flex;
    align-items: center;
    gap: 2px;
    transition: opacity 0.15s;
  }
  .marks .tool {
    width: 32px;
    height: 32px;
  }
  .dimmed {
    opacity: 0.35;
  }
  .dots {
    gap: 5px;
  }
  .dot {
    width: 20px;
    height: 20px;
    padding: 0;
    border-radius: 50%;
    background: var(--c);
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--text) 32%, transparent);
    transition: transform 0.18s cubic-bezier(0.3, 1.7, 0.5, 1);
  }
  .dot:hover:not(:disabled) {
    transform: scale(1.14);
  }
  .dot.on {
    transform: scale(1.12);
    box-shadow:
      0 0 0 2px var(--bg),
      0 0 0 4px var(--accent);
  }
  .size {
    width: 24px;
    height: 28px;
    padding: 0;
    display: grid;
    place-items: center;
    background: transparent;
    border-radius: 8px;
  }
  .size:hover:not(:disabled) {
    background: var(--l-hover, color-mix(in srgb, var(--text) 8%, transparent));
  }
  .size i {
    border-radius: 50%;
    background: color-mix(in srgb, var(--text) 50%, transparent);
  }
  .size.on i {
    background: var(--accent);
  }
  .held {
    box-shadow: var(--inset-sm);
    color: var(--accent-text);
  }
</style>
