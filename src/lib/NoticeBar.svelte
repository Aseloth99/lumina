<script lang="ts">
  /** The publisher's announcement (it rides on the update check): plain text, an optional link on macik.com.tr, × for good. */
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import type { Notice } from "./api";
  import { call, on } from "./backend";
  import { pane } from "./stage.svelte";
  import { store } from "./store.svelte";
  import { tr } from "./tr";

  let { top, middle }: { top: number; middle: number } = $props();
  let notice = $state.raw<Notice | null>(null);
  const shown = $derived(notice && notice.id !== store.settings.dismissed_notice && !store.full && !store.desk && !store.crop ? notice : null);

  onMount(() => {
    let off = () => {};
    const read = () => call<Notice | null>("notice").then((n) => (notice = n)).catch(() => {});
    void read();
    void on("notice", read).then((f) => (off = f));
    return () => off();
  });
</script>

{#if shown}
  <div class={["bar", "notice", { warn: shown.level === "warn" }]} role="status" style:top="{top}px" style:left="{middle}px" {@attach pane(14)}>
    <Icon name={shown.level === "warn" ? "warning" : "info"} size={16} />
    <p>{shown.text}</p>
    {#if shown.url}<button class="btn" onclick={() => store.cmd("link", { url: shown.url })}><Icon name="external" size={14} />{tr("open")}</button>{/if}
    <button class="x" aria-label={tr("close")} onclick={() => store.set({ dismissed_notice: shown.id })}><Icon name="x" size={14} /></button>
  </div>
{/if}

<style>
  .notice {
    position: absolute;
    z-index: 13;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    gap: 10px;
    width: max-content;
    max-width: min(560px, calc(100% - 60px));
    padding: 8px 8px 8px 14px;
    border-radius: 14px;
    color: var(--accent-text);
  }
  .warn {
    color: var(--warn-text);
  }
  p {
    margin: 0;
    color: var(--text);
    font-size: 13px;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
  .btn {
    flex: none;
    height: 28px;
    padding: 0 10px;
    font-size: 12.5px;
  }
  .x {
    flex: none;
    display: grid;
    place-items: center;
    width: 28px;
    height: 28px;
    border-radius: 9px;
    color: var(--muted);
  }
  .x:hover {
    color: var(--text);
    background: color-mix(in srgb, var(--text) 10%, transparent);
  }
</style>
