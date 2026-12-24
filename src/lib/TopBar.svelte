<script lang="ts">
  /** The upper row: gallery, the file's name, the menu and the window's own buttons. Its empty parts move the window. */
  import Icon from "./Icon.svelte";
  import { call } from "./backend";
  import { middle } from "./format";
  import { chipRows, moreRows } from "./menus";
  import { pane } from "./stage.svelte";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr, trf } from "./tr";
  import { ui } from "./ui.svelte";
  import { update } from "./update.svelte";

  const n = $derived(store.now);
  const room = $derived(Math.max(14, Math.floor((ui.w - 420) / 8.2)));
  const offer = $derived(update.offer?.version ?? null);

  async function more(el: HTMLElement) {
    const [recent, openWith] = await Promise.all([call<string[]>("recent").catch(() => []), call<boolean>("open_with_list", {}).catch(() => false)]);
    ui.menu(moreRows(recent.slice(0, 12), openWith, offer), el);
  }
</script>

<div class="top" role="presentation" onmouseenter={() => ui.overBar++} onmouseleave={() => ui.overBar--}>
  <div class="side">
    <div class="bar cap" {@attach pane(17)}>
      <button class={["tool", { on: store.gallery }]} disabled={!store.state?.count} aria-label={tr("gallery")} aria-pressed={store.gallery} onclick={() => store.toggleGallery()} {@attach tip(() => `${tr("gallery")} (G)`)}><Icon name="grid" size={18} /></button>
      <span class="brand"><Icon name="logo" size={17} />Lumina</span>
    </div>
  </div>

  {#if n && !store.gallery}
    <div class="bar cap chip" {@attach pane(17)}>
      <button class="name" onclick={(e) => ui.menu(chipRows(), e.currentTarget)} ondblclick={() => store.leave(() => store.askRename())} {@attach tip(() => (n.name.length > room ? n.name : undefined))}>
        {#if n.live}<span class="tag">{tr("live")}</span>{:else if n.kind === "raw"}<span class="tag">RAW</span>{:else if n.hdr}<span class="tag">HDR</span>{/if}
        <span class="txt">{middle(n.name, room)}</span>
        <Icon name="down" size={12} />
      </button>
    </div>
  {:else if store.gallery}
    <b class="where">{store.state?.source === "stars" ? tr("starsTitle") : store.state?.source === "files" ? tr("filesTitle") : (store.state?.folder?.split("\\").filter(Boolean).pop() ?? "")}</b>
  {/if}

  <div class="side end">
    <div class="bar cap" {@attach pane(17)}>
      {#if offer}
        <button class="upd" onclick={() => (store.sheet = "update")} {@attach tip(() => trf("updateTip", { v: offer }))}><Icon name="update" size={15} />{tr("updateChip")}</button>
      {/if}
      <button class="tool" aria-label={tr("more")} aria-haspopup="menu" onclick={(e) => more(e.currentTarget)} {@attach tip(() => tr("more"))}><Icon name="more" size={18} /></button>
      <button class="tool" aria-label={tr("settings")} onclick={() => (store.sheet = "general")} {@attach tip(() => `${tr("settings")} (Ctrl+,)`)}><Icon name="gear" size={18} /></button>
      <span class="divider"></span>
      <button class="tool win" aria-label={tr("minimize")} onclick={() => store.win("minimize")}><Icon name="minus" size={16} /></button>
      <button class="tool win" aria-label={tr(store.state?.max ? "restore" : "maximize")} onclick={() => store.win(store.full ? "window" : "maximize")}><Icon name={store.state?.max || store.full ? "squares" : "square"} size={14} /></button>
      <button class="tool win x" aria-label={tr("closeWindow")} onclick={() => store.win("close")}><Icon name="x" size={16} /></button>
    </div>
  </div>
</div>

<style>
  .top {
    position: relative;
    display: flex;
    align-items: center;
    gap: 10px;
    height: 36px;
  }
  .side {
    flex: 1 1 0;
    display: flex;
    min-width: 0;
  }
  .end {
    justify-content: flex-end;
  }
  .cap {
    display: flex;
    align-items: center;
    height: 36px;
    padding: 0 4px;
    gap: 1px;
    border-radius: 17px;
    flex: none;
  }
  .cap .tool {
    width: 32px;
    height: 28px;
  }
  /* on the window's own body the upper row lies flat */
  :global(:root:not([data-style="glass"])) .cap {
    background: transparent;
    box-shadow: none;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 0 10px 0 5px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.01em;
    pointer-events: none;
  }
  .brand :global(svg) {
    color: var(--accent-text);
  }
  :global(:root[data-style="glass"]) .brand :global(svg) {
    color: color-mix(in srgb, var(--accent) 80%, var(--text));
  }
  .chip {
    flex: 0 1 auto;
    min-width: 0;
  }
  .name {
    display: flex;
    align-items: center;
    gap: 7px;
    height: 28px;
    padding: 0 9px 0 11px;
    min-width: 0;
    border-radius: 13px;
    background: transparent;
    font-size: 13px;
    font-weight: 600;
  }
  .name:hover {
    background: var(--l-hover, color-mix(in srgb, var(--text) 8%, transparent));
  }
  .name :global(svg) {
    opacity: 0.6;
    flex: none;
  }
  .txt {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .tag {
    font-size: 9.5px;
    font-weight: 750;
    letter-spacing: 0.04em;
    padding: 2px 6px;
    border-radius: 7px;
    background: color-mix(in srgb, var(--text) 16%, transparent);
  }
  .where {
    font-size: 14px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    pointer-events: none;
  }
  .upd {
    display: flex;
    align-items: center;
    gap: 6px;
    height: 27px;
    padding: 0 11px 0 8px;
    margin-right: 3px;
    border-radius: 13px;
    background: var(--accent-fill);
    color: var(--on-accent);
    font-size: 12px;
    font-weight: 650;
  }
  .upd:hover {
    filter: brightness(1.07);
  }
  .x:hover:not(:disabled) {
    background: #e5392f;
    color: #fff;
  }
  @media (max-width: 620px) {
    .brand {
      display: none;
    }
  }
</style>
