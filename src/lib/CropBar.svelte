<script lang="ts">
  /** In the dock's place while the frame is open. */
  import Icon from "./Icon.svelte";
  import { aspect, fitted, isWhole, RATIOS, WHOLE, type Ratio } from "./crop";
  import { pane } from "./stage.svelte";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr } from "./tr";
  import { ui } from "./ui.svelte";
  const c = $derived(store.crop!);
  const size = $derived.by((): [number, number] => {
    const s = store.desk?.size ?? store.now?.full ?? [store.view?.w ?? 1, store.view?.h ?? 1];
    return store.adjust.rotation % 2 ? [s[1], s[0]] : [s[0], s[1]];
  });
  const tall = $derived(size[1] > size[0]);
  const name = (r: Ratio) => (r === "free" ? tr("ratio_free") : r === "original" ? tr("ratio_original") : tall && r !== "1:1" ? r.split(":").reverse().join(":") : r);
  function take(r: Ratio) {
    const a = aspect(r, size[0], size[1]);
    store.crop = { ...c, ratio: r, frame: fitted(c.frame, a === null ? null : (a * size[1]) / size[0]) };
    void store.set({ crop_ratio: r });
  }
</script>

<div class="room">
  <div class="bar crop" bind:offsetHeight={ui.dockH} {@attach pane(18)}>
    <div class="chips">
      {#each RATIOS as r (r)}<button class={["chip num", { on: c.ratio === r }]} aria-pressed={c.ratio === r} onclick={() => take(r)}>{name(r)}</button>{/each}
    </div>
    <span class="divider"></span>
    <button class="tool" aria-label={tr("turnLeft")} onclick={() => store.turnEdit(-1)} {@attach tip(() => `${tr("turnLeft")} (L)`)}><Icon name="turnLeft" size={18} /></button>
    <button class="tool" aria-label={tr("turnRight")} onclick={() => store.turnEdit(1)} {@attach tip(() => `${tr("turnRight")} (R)`)}><Icon name="turnRight" size={18} /></button>
    <button class="tool" disabled={isWhole(c.frame)} aria-label={tr("cropWhole")} onclick={() => (store.crop = { ...c, frame: WHOLE, ratio: "free" })} {@attach tip(() => tr("cropWhole"))}><Icon name="full" size={18} /></button>
    <span class="divider"></span>
    <button class="btn sm" onclick={() => store.cancelCrop()}>{tr("cancel")}</button>
    <button class="btn sm primary" disabled={!store.desk?.ready || (c.direct && isWhole(c.frame) && !store.adjust.rotation)} onclick={() => store.applyCrop()}>{tr(c.direct ? "cropSave" : "apply")}</button>
  </div>
</div>

<style>
  .room {
    display: flex;
    justify-content: center;
    pointer-events: none;
  }
  .crop {
    pointer-events: auto;
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    align-items: center;
    gap: 6px 7px;
    max-width: 100%;
    padding: 8px 12px;
    animation: rise 0.22s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 2px;
  }
  .chip {
    height: 30px;
    padding: 0 11px;
    border-radius: 10px;
    background: transparent;
    font-size: 12.5px;
    font-weight: 600;
  }
  .chip:hover {
    background: var(--l-hover, color-mix(in srgb, var(--text) 8%, transparent));
  }
  .chip.on {
    background: var(--accent-fill);
    color: var(--on-accent);
  }
  .btn.sm {
    min-height: 30px;
    padding: 0 13px;
  }
</style>
