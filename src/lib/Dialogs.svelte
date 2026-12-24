<script lang="ts">
  /** The questions, and the card with the keys. */
  import { onMount } from "svelte";
  import Dialog from "./Dialog.svelte";
  import ExportDialog from "./ExportDialog.svelte";
  import { errorKey, call } from "./backend";
  import type { Key } from "./i18n";
  import { store } from "./store.svelte";
  import { tr, trf, tx } from "./tr";

  const d = $derived(store.dialog!);
  const shut = () => (store.dialog = null);
  let name = $state("");
  let wrong = $state("");
  let busy = $state(false);
  let field = $state<HTMLInputElement>();
  let yes = $state<HTMLButtonElement>();
  onMount(() => {
    if (d.kind === "rename") {
      name = d.name;
      // the ending stays unless it is meant
      requestAnimationFrame(() => {
        field?.focus();
        field?.setSelectionRange(0, d.kind === "rename" && d.name.includes(".") ? d.name.lastIndexOf(".") : 999);
      });
    } else yes?.focus();
  });
  async function rename() {
    if (d.kind !== "rename" || busy) return;
    if (name.trim() === d.name) return shut();
    busy = true;
    try {
      await call("rename", { path: d.path, name: name.trim() });
      shut();
    } catch (e) {
      wrong = errorKey(e);
      field?.focus();
    }
    busy = false;
  }
  async function reset() {
    shut();
    if ((await store.cmd("reset_settings")) !== undefined) store.say("success", "resetDone");
  }
  const T: [Key, [Key, string][]][] = [
    ["kBrowse", [["kArrows", "← →"], ["kAlways", "A  D"], ["kEnds", "Home  End"], ["gallery", "G"], ["starOn", "F"], ["slideshow", "F5"]]],
    ["kView", [["kZoom", "+  −"], ["kZoom", "@kWheel"], ["fit", "0"], ["actual", "1"], ["fill", "2"], ["turn", "R  L"], ["full", "F11"], ["full", "@kDouble"], ["details", "I"]]],
    ["kVideo", [["play", "@space"], ["kSeek", "Shift + ← →"], ["kFrames", ",  ."], ["kSpeed", "[  ]  ⌫"], ["loop", "Ctrl + L"], ["abLoop", "K"], ["kVolume", "↑ ↓"], ["kTracks", "V  B"], ["saveFrame", "S"]]],
    ["kWork", [["edit", "E"], ["crop", "C"], ["marksMenu", "P"], ["before", "O"], ["kUndo", "Ctrl + Z / Y"], ["saveCopy", "Ctrl + S"], ["export", "Ctrl + Shift + X"], ["copyTheText", "T"]]],
    ["kFile", [["copyTheFile", "Ctrl + C"], ["copyTheImage", "Ctrl + Shift + C"], ["rename", "F2"], ["trash", "Del"], ["eraseMenu", "Shift + Del"], ["showInExplorer", "Ctrl + E"], ["openFile", "Ctrl + O"], ["newWindow", "Ctrl + N"], ["settings", "Ctrl + ,"]]],
  ];
  const keyName = (k: string) => (k === "@space" ? (store.lang === "tr" ? "Boşluk" : "Space") : k.startsWith("@") ? tr(k.slice(1) as Key) : k);
</script>

{#if d.kind === "export"}
  <ExportDialog paths={d.paths} />
{:else if d.kind === "erase"}
  <Dialog title={tr("eraseTitle")} icon="trash" onClose={shut}>
    <p class="ask">{d.count > 1 ? trf("eraseAskMany", { n: d.count }) : trf("eraseAsk", { name: d.name })}</p>
    <p class="hint">{tr("eraseHint")}{#if d.pair}{" "}{tr(d.count > 1 ? "erasePairs" : "erasePair")}{/if}</p>
    {#snippet actions()}
      <button class="btn" bind:this={yes} onclick={shut}>{tr("cancel")}</button>
      <button class="btn danger" onclick={() => store.erase(d.paths)}>{tr("eraseYes")}</button>
    {/snippet}
  </Dialog>
{:else if d.kind === "rename"}
  <Dialog title={tr("renameTitle")} icon="edit" onClose={shut}>
    <input class={["field", { bad: wrong }]} bind:this={field} bind:value={name} spellcheck="false" maxlength="240" aria-label={tr("dName")} oninput={() => (wrong = "")} onkeydown={(e) => (e.stopPropagation(), e.key === "Enter" && rename(), e.key === "Escape" && shut())} />
    {#if wrong}<p class="hint tone-bad" role="alert">{tx(wrong)}</p>{/if}
    {#snippet actions()}
      <button class="btn" onclick={shut}>{tr("cancel")}</button>
      <button class="btn primary" disabled={busy || !name.trim()} onclick={rename}>{tr("renameYes")}</button>
    {/snippet}
  </Dialog>
{:else if d.kind === "leave"}
  <Dialog title={tr("unsavedTitle")} icon="save" onClose={shut} backdropCloses={false}>
    <p class="ask">{tr(store.marking ? "unsavedMarks" : "unsavedAsk")}</p>
    {#snippet actions()}
      <button class="btn" onclick={shut}>{tr("cancel")}</button>
      <button
        class="btn"
        onclick={() => {
          const then = d.then;
          shut();
          void store.cmd("work_over").then((r) => r !== undefined && then());
        }}>{tr("dontSave")}</button
      >
      <button class="btn primary" bind:this={yes} onclick={() => store.saveWork(false, d.then)}>{tr("saveCopy")}</button>
    {/snippet}
  </Dialog>
{:else if d.kind === "overwrite"}
  <Dialog title={tr("overwrite")} icon="warning" onClose={shut}>
    <p class="ask">{trf("overwriteAsk", { name: store.now?.name ?? "" })}</p>
    <p class="hint">{tr("overwriteHint")}</p>
    {#snippet actions()}
      <button class="btn" bind:this={yes} onclick={shut}>{tr("cancel")}</button>
      <button class="btn danger" onclick={() => store.saveWork(true)}>{tr("overwrite")}</button>
    {/snippet}
  </Dialog>
{:else if d.kind === "reset"}
  <Dialog title={tr("resetSettings")} icon="refresh" onClose={shut}>
    <p class="ask">{tr("resetAsk")}</p>
    <p class="hint">{tr("resetHint")}</p>
    {#snippet actions()}
      <button class="btn" bind:this={yes} onclick={shut}>{tr("cancel")}</button>
      <button class="btn primary" onclick={reset}>{tr("resetSettings")}</button>
    {/snippet}
  </Dialog>
{:else if d.kind === "shortcuts"}
  <Dialog title={tr("shortcuts")} icon="keyboard" size="big" onClose={shut}>
    <div class="keys">
      {#each T as [title, rows] (title)}
        <section>
          <h4>{tr(title)}</h4>
          {#each rows as [label, keys], i (i)}<div><span>{tr(label).replace("…", "")}</span><kbd>{keyName(keys)}</kbd></div>{/each}
        </section>
      {/each}
    </div>
  </Dialog>
{/if}

<style>
  .ask {
    font-size: 13.5px;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }
  .keys {
    columns: 3 210px;
    column-gap: 26px;
  }
  .keys section {
    break-inside: avoid;
    padding-bottom: 14px;
  }
  h4 {
    font-size: 12px;
    color: var(--accent-text);
    margin-bottom: 5px;
  }
  .keys div {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    padding: 3.5px 0;
    font-size: 12.5px;
  }
  kbd {
    font: inherit;
    font-weight: 650;
    font-size: 11.5px;
    color: var(--muted);
    white-space: pre;
  }
</style>
