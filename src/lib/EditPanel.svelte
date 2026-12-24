<script lang="ts">
  /** Light, colour, detail and shape of the photo. What is seen is what is saved: both come from the same function. */
  import EditSlider from "./EditSlider.svelte";
  import Icon from "./Icon.svelte";
  import type { Adjust } from "./api";
  import { signed } from "./format";
  import type { Key } from "./i18n";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr, tx } from "./tr";

  const d = $derived(store.desk);
  const off = $derived(!d?.ready || !!d?.saving);
  let kept: Adjust | null = null;
  type Num = Exclude<keyof Adjust, "crop" | "rotation">;
  const GROUPS: { title: Key; icon: string; rows: { key: Num; label: Key; min?: number }[] }[] = [
    { title: "gLight", icon: "sun", rows: [{ key: "exposure", label: "exposure" }, { key: "contrast", label: "contrast" }, { key: "highlights", label: "highlights" }, { key: "shadows", label: "shadows" }] },
    { title: "gColour", icon: "palette", rows: [{ key: "vibrance", label: "vibrance" }, { key: "saturation", label: "saturation" }, { key: "temperature", label: "temperature" }] },
    { title: "gDetail", icon: "sparkle", rows: [{ key: "clarity", label: "clarity" }, { key: "sharpness", label: "sharpness", min: 0 }, { key: "vignette", label: "vignette" }] },
  ];
  const start = () => (kept = store.adjust);
  function put(key: Num, v: number) {
    store.change({ [key]: v }, kept);
    kept = null;
  }
  const show = (v: number) => signed(v, store.lang);
  const degrees = (v: number) => `${signed(v, store.lang, 1)}°`;
  const keep = $derived(d?.keep ?? null);
</script>

<svelte:window onblur={() => store.showBefore(false)} />

<div class="edit">
  <header>
    <h2>{tr("editTitle")}</h2>
    <button class="btn sm" disabled={off} onclick={() => store.auto()} {@attach tip(() => tr("autoTip"))}><Icon name="wand" size={14} />{tr("auto")}</button>
    <button
      class={["btn sm", { held: store.before }]}
      disabled={off || !d?.changed}
      onpointerdown={(e) => (e.currentTarget.setPointerCapture(e.pointerId), store.showBefore(true))}
      onpointerup={() => store.showBefore(false)}
      onpointercancel={() => store.showBefore(false)}
      {@attach tip(() => tr("beforeTip"))}><Icon name="eye" size={14} />{tr("before")}</button
    >
    <button class="tool" aria-label={tr("close")} onclick={() => store.leave(() => {})}><Icon name="x" size={16} /></button>
  </header>

  <div class="body">
    {#if d?.failed}<p class="note bad">{tx(d.failed)}</p>{:else if !d?.ready}<p class="note"><i class="spin"></i>{tr("loadingFull")}</p>{/if}
    <section>
      <h3><Icon name="crop" size={14} />{tr("gShape")}</h3>
      <div class="shape">
        <button class={["btn sm", { held: !!store.crop }]} disabled={off} onclick={() => (store.crop ? store.cancelCrop() : store.openCrop(false))}><Icon name="crop" size={15} />{tr("cropShort")}</button>
        <button class="btn sm ic" disabled={off} aria-label={tr("turnLeft")} onclick={() => store.turnEdit(-1)} {@attach tip(() => `${tr("turnLeft")} (L)`)}><Icon name="turnLeft" size={15} /></button>
        <button class="btn sm ic" disabled={off} aria-label={tr("turnRight")} onclick={() => store.turnEdit(1)} {@attach tip(() => `${tr("turnRight")} (R)`)}><Icon name="turnRight" size={15} /></button>
        <button class="btn sm" disabled={!!d?.saving} onclick={() => store.work("marks")}><Icon name="pen" size={14} />{tr("marksMenu")}</button>
      </div>
      <EditSlider label={tr("straighten")} value={store.adjust.straighten} min={-15} max={15} step={0.1} text={degrees} disabled={off} onstart={start} oninput={(v) => put("straighten", v)} />
    </section>
    {#each GROUPS as g (g.title)}
      <section>
        <h3><Icon name={g.icon} size={14} />{tr(g.title)}</h3>
        {#each g.rows as r (r.key)}
          <EditSlider label={tr(r.label)} value={store.adjust[r.key]} min={r.min ?? -100} text={show} disabled={off} onstart={start} oninput={(v) => put(r.key, v)} />
        {/each}
      </section>
    {/each}
  </div>

  <footer>
    <div class="hist">
      <button class="tool" disabled={!store.past.length || off} aria-label={tr("undo")} onclick={() => store.undoEdit()} {@attach tip(() => `${tr("undo")} (Ctrl+Z)`)}><Icon name="undo" size={17} /></button>
      <button class="tool" disabled={!store.future.length || off} aria-label={tr("redo")} onclick={() => store.redoEdit()} {@attach tip(() => `${tr("redo")} (Ctrl+Y)`)}><Icon name="redo" size={17} /></button>
      <span></span>
      <button class="btn sm" disabled={!d?.changed || off} onclick={() => store.resetEdit()} {@attach tip(() => tr("resetTip"))}>{tr("reset")}</button>
      <button class="btn sm" disabled={!d?.changed || off || keep !== null && keep !== ""} onclick={() => (store.dialog = { kind: "overwrite", of: store.now?.path })} {@attach tip(() => (keep ? tx(`keep_${keep}`) : undefined))}>{tr("overwrite")}</button>
    </div>
    <button class="btn primary" disabled={!d?.changed || off} onclick={() => store.saveWork(false)}>{#if d?.saving}<i class="spin"></i>{tr("saving")}{:else}<Icon name="save" size={16} />{tr("saveCopy")}{/if}</button>
  </footer>
</div>

<style>
  .edit {
    height: 100%;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  header {
    display: flex;
    align-items: center;
    gap: 7px;
    padding: 9px 9px 7px 18px;
  }
  h2 {
    flex: 1;
    font-size: 14px;
    font-weight: 700;
  }
  .btn {
    background: color-mix(in srgb, var(--bg) 60%, transparent);
  }
  :global(:root:not([data-style="glass"])) .btn {
    background: var(--bg);
  }
  .btn.primary {
    background: var(--accent-fill);
  }
  .held {
    box-shadow: var(--inset-sm);
    color: var(--accent-text);
  }
  .body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 2px 8px 10px 18px;
    scrollbar-gutter: stable;
  }
  section {
    display: flex;
    flex-direction: column;
    gap: 7px;
    padding: 11px 0 13px;
  }
  section + section {
    border-top: 1px solid color-mix(in srgb, var(--text) 11%, transparent);
  }
  h3 {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    font-weight: 700;
    margin-bottom: 2px;
  }
  h3 :global(svg) {
    color: var(--accent-text);
  }
  :global(:root[data-style="glass"]) h3 :global(svg) {
    color: color-mix(in srgb, var(--accent) 70%, var(--text));
  }
  .shape {
    display: flex;
    flex-wrap: wrap;
    gap: 7px;
    margin-bottom: 3px;
  }
  .ic {
    padding: 0 8px;
  }
  .note {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    color: var(--muted);
    padding: 3px 0 6px;
  }
  .note.bad {
    color: var(--bad-text);
  }
  footer {
    display: flex;
    flex-direction: column;
    gap: 9px;
    padding: 10px 16px 14px 14px;
    border-top: 1px solid color-mix(in srgb, var(--text) 11%, transparent);
  }
  .hist {
    display: flex;
    align-items: center;
    gap: 5px;
  }
  .hist span {
    flex: 1;
  }
  .spin {
    width: 12px;
    height: 12px;
    border-radius: 50%;
    border: 2px solid currentColor;
    border-right-color: transparent;
    animation: turn 0.7s linear infinite;
  }
  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
</style>
