<script lang="ts">
  /** The bar below the picture. A narrow window hides the rarer buttons first; all of them are in the menus and on keys, too. */
  import { tick } from "svelte";
  import Icon from "./Icon.svelte";
  import SeekBar from "./SeekBar.svelte";
  import Strip from "./Strip.svelte";
  import Volume from "./Volume.svelte";
  import { run } from "./actions";
  import { clock, zoomText } from "./format";
  import type { Key } from "./i18n";
  import { shortcut, type Action } from "./keys";
  import { speedRows, speedText, trackRows } from "./menus";
  import { pane } from "./stage.svelte";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr, trf } from "./tr";
  import { ui } from "./ui.svelte";

  const f = $derived(store.film);
  const n = $derived(store.now);
  const count = $derived(store.state?.count ?? 0);
  const index = $derived(store.state?.index ?? 0);
  const film = $derived(n?.kind === "film");
  const playable = $derived(film || n?.live || (f?.open ?? false));
  const playing = $derived(!!f?.open && !f.paused && !f.ended);
  /** The row with the time: films, and a Live Photo that runs. */
  const seek = $derived(f?.open && (!f.live || playing) && f.length > 0 ? f : null);
  const strip = $derived(!!store.settings.strip_open && count > 1 && !store.full);
  const pages = $derived(n && n.pages > 1 && !n.moves ? n : null);
  const canTurn = $derived(!!store.view);
  const marksOn = $derived(store.still && !store.full);

  const T = (key: Key, a: Action | null) => tip(() => (a && shortcut(a, store.lang === "tr") ? `${tr(key)} (${shortcut(a, store.lang === "tr")})` : tr(key)));

  // ---- the counter: rolls to the new number, and takes one when it is clicked
  let way = $state(1);
  let before = 0;
  $effect.pre(() => {
    way = index >= before ? 1 : -1;
    before = index;
  });
  let typing = $state(false);
  let input = $state<HTMLInputElement>();
  async function type() {
    typing = true;
    await tick();
    input?.select();
  }
  function typed(e: KeyboardEvent) {
    e.stopPropagation();
    if (e.key === "Escape") typing = false;
    if (e.key !== "Enter") return;
    const to = Math.round(Number(input?.value));
    typing = false;
    if (Number.isFinite(to) && to >= 1) store.goIndex(Math.min(count, to) - 1);
  }
  function zoomMenu(el: HTMLElement) {
    const v = store.view;
    ui.menu(
      [
        { kind: "item", icon: "fit", label: tr("fit"), keys: "0", check: v?.mode === "fit", act: () => store.look("fit") },
        { kind: "item", icon: "fillView", label: tr("fill"), keys: "2", check: v?.place === "fill", act: () => store.look("fill") },
        { kind: "item", icon: "actual", label: tr("actual"), keys: "1", check: !!v && Math.abs(v.scale - 1) < 0.005, act: () => store.look("actual") },
        { kind: "sep" },
        ...[0.5, 2, 4, 8].map((s) => ({ kind: "item" as const, icon: "search", label: zoomText(s, store.lang), act: () => store.scale(s) })),
      ],
      el,
    );
  }
</script>

{#snippet b(key: Key, icon: string, a: Action, cls = "", o: { on?: boolean; off?: boolean } = {})}
  <button class={["tool", cls, { on: o.on }]} disabled={o.off} aria-label={tr(key)} aria-pressed={o.on} onclick={() => run(a)} {@attach T(key, a)}><Icon name={icon} size={19} /></button>
{/snippet}

<div class="room">
  <div class={["bar dock", { strips: strip, seeks: seek }]} role="toolbar" aria-label="Lumina" tabindex="-1" bind:offsetHeight={ui.dockH} onmouseenter={() => ui.overBar++} onmouseleave={() => ui.overBar--} {@attach pane(18)}>
    {#if seek}
      <div class="row time">
        <span class="num t">{clock(store.time)}</span>
        <SeekBar film={seek} />
        <span class="num t">{clock(seek.length)}</span>
        {#if !seek.live}
          <span class="set">
            {@render b("frameBack", "stepBack", "frameBack", "small h2")}
            {@render b("frameForward", "step", "frameForward", "small h2")}
            <button class={["tool small speed num", { on: seek.speed !== 1 }]} aria-label={tr("playSpeed")} onclick={(e) => ui.menu(speedRows(), e.currentTarget)} {@attach tip(() => `${tr("playSpeed")} ([ ])`)}>{speedText(seek.speed)}</button>
            {@render b("loop", "loop", "loop", "small", { on: seek.loop })}
            <button class={["tool small h2", { on: seek.a !== null }]} aria-label={tr("abLoop")} onclick={() => run("ab")} {@attach T("abLoop", "ab")}><b class="abt">A–B</b></button>
            <button class="tool small" aria-label={tr("tracks")} onclick={(e) => ui.menu(trackRows(), e.currentTarget)} {@attach T("tracks", null)}><Icon name="subtitles" size={18} /></button>
          </span>
        {/if}
      </div>
    {/if}

    {#if strip}<Strip />{/if}

    <div class="row main">
      <div class="zone left">
        {@render b("previous", "back", "previous", "", { off: count < 2 })}
        {#if typing}
          <input class="count num edit" bind:this={input} value={index + 1} inputmode="numeric" aria-label={tr("goTo")} onkeydown={typed} onblur={() => (typing = false)} />
        {:else}
          <button class="count num" onclick={type} disabled={count < 2} aria-label={tr("counterTip")} {@attach tip(() => tr("counterTip"))}>
            <span class="roll" style:min-width="{String(count).length}ch">{#key index}<i class={way > 0 ? "up" : "down"}>{count ? index + 1 : 0}</i>{/key}</span><em>/ {count}</em>
          </button>
        {/if}
        {@render b("next", "next", "next", "", { off: count < 2 })}
        {#if pages}
          <span class="divider h3"></span>
          <span class="pages num h3">
            <button class="tool small" disabled={pages.page < 1} aria-label={tr("previous")} onclick={() => store.cmd("page", { to: pages.page - 1 })}><Icon name="up" size={15} /></button>
            {trf("pageOf", { n: pages.page + 1, of: pages.pages })}
            <button class="tool small" disabled={pages.page + 1 >= pages.pages} aria-label={tr("next")} onclick={() => store.cmd("page", { to: pages.page + 1 })}><Icon name="down" size={15} /></button>
          </span>
        {/if}
      </div>

      <div class="zone mid">
        {#if playable}
          <button class={["orb", { live: !film, playing }]} aria-label={tr(playing ? "pause" : film ? "play" : "playLive")} onclick={() => run("play")} {@attach T(playing ? "pause" : film ? "play" : "playLive", "play")}>
            {#if film}
              {#key playing}<span class="flip"><Icon name={playing ? "pause" : "play"} size={19} /></span>{/key}
            {:else}
              <Icon name="live" size={22} />
            {/if}
            {#if f && (f.slow || !f.open)}<i class="halo"></i>{/if}
          </button>
          {#if f?.open}<Volume film={f} />{/if}
          <span class="divider"></span>
        {/if}
        {@render b("turnRight", "turnRight", "turnRight", "h4", { off: !canTurn })}
        <span class="zoom h5">
          {@render b("zoomOut", "minus", "zoomOut", "", { off: !store.view })}
          <button class="pct num" disabled={!store.view} aria-label={tr("viewMenu")} onclick={(e) => zoomMenu(e.currentTarget)}>{store.view ? zoomText(store.view.scale, store.lang) : "—"}</button>
          {@render b("zoomIn", "plus", "zoomIn", "", { off: !store.view })}
        </span>
        {#if store.view?.mode === "fit"}
          {@render b("fill", "fillView", "fill", "h1", { off: !store.view })}
        {:else}
          {@render b("fit", "fit", "fit", "h1", { off: !store.view })}
        {/if}
        {#if store.still}
          <span class="divider h2"></span>
          {@render b("crop", "crop", "crop", "h2", { on: !!store.crop })}
          {@render b("edit", "sliders", "edit", "h4", { on: store.editing })}
          {#if marksOn}{@render b("marksMenu", "pen", "marks", "h2")}{/if}
        {:else if film}
          <span class="divider h2"></span>
          {@render b("saveFrame", "camera", "saveFrame", "h2")}
        {/if}
      </div>

      <div class="zone right">
        <button class={["tool star h6", { lit: store.state?.star }]} disabled={!n} aria-label={tr(store.state?.star ? "starOff" : "starOn")} aria-pressed={store.state?.star} onclick={() => run("star")} {@attach T(store.state?.star ? "starOff" : "starOn", "star")}>
          {#key store.state?.star}<span class="flip"><Icon name={store.state?.star ? "starFull" : "star"} size={19} /></span>{/key}
          {#key store.burst}{#if store.burst && store.state?.star}<span class="burst">{#each { length: 8 } as _, k (k)}<i style:--a="{k * 45}deg"></i>{/each}</span>{/if}{/key}
        </button>
        {@render b("details", "info", "details", "h6", { on: store.details, off: !n })}
        {@render b("trash", "trash", "trash", "h5", { off: !n })}
        <span class="divider h1"></span>
        {@render b(store.full ? "fullOff" : "full", store.full ? "fullOff" : "full", "full")}
        {#if !store.full}
          <button class={["tool h1", { on: store.settings.strip_open }]} disabled={count < 2} aria-label={tr("strip")} aria-pressed={!!store.settings.strip_open} onclick={() => store.set({ strip_open: !store.settings.strip_open })} {@attach tip(() => tr("strip"))}><Icon name="strip" size={19} /></button>
        {/if}
      </div>
    </div>
  </div>
</div>

<style>
  .room {
    container-type: inline-size;
    display: flex;
    justify-content: center;
    pointer-events: none;
  }
  .dock {
    pointer-events: auto;
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 5px 10px;
    outline: none;
  }
  :global(:root[data-style="glass"]) .dock {
    width: auto;
    max-width: 100%;
  }
  :global(:root[data-style="glass"]) .dock.strips,
  :global(:root[data-style="glass"]) .dock.seeks {
    width: min(100%, 1060px);
  }
  .row {
    display: flex;
    align-items: center;
    min-width: 0;
  }
  .main {
    justify-content: space-between;
    gap: 14px;
    min-height: 40px;
  }
  .zone {
    display: flex;
    align-items: center;
    gap: 3px;
    min-width: 0;
  }
  .left,
  .right {
    flex: 1 1 0;
  }
  :global(:root[data-style="glass"]) .dock:not(.strips, .seeks) :is(.left, .right) {
    flex: none;
  }
  .right {
    justify-content: flex-end;
  }
  .time {
    gap: 10px;
    padding: 2px 6px 0;
  }
  .t {
    font-size: 11.5px;
    font-weight: 600;
    min-width: 32px;
    text-align: center;
  }
  .set {
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .small {
    width: 30px;
    height: 26px;
    border-radius: 9px;
  }
  .speed {
    width: auto;
    min-width: 42px;
    padding: 0 7px;
    font-size: 12px;
    font-weight: 650;
  }
  .abt {
    font-size: 10.5px;
    letter-spacing: -0.02em;
    white-space: nowrap;
  }
  .count {
    height: 30px;
    padding: 0 8px;
    border-radius: 10px;
    background: transparent;
    font-size: 13px;
    font-weight: 650;
    white-space: nowrap;
  }
  .count:hover:not(:disabled) {
    background: var(--l-hover, color-mix(in srgb, var(--text) 8%, transparent));
  }
  .count em {
    font-style: normal;
    font-weight: 500;
    color: var(--muted);
    margin-left: 5px;
  }
  .count.edit {
    width: 76px;
    border: 0;
    color: var(--text);
    font: inherit;
    font-weight: 650;
    text-align: center;
    box-shadow: var(--inset-sm);
  }
  .roll {
    display: inline-block;
    text-align: right;
  }
  .roll i {
    display: inline-block;
    font-style: normal;
    animation: up 0.2s cubic-bezier(0.2, 0.8, 0.3, 1);
  }
  .roll i.down {
    animation-name: down;
  }
  @keyframes up {
    from {
      opacity: 0;
      transform: translateY(9px);
    }
  }
  @keyframes down {
    from {
      opacity: 0;
      transform: translateY(-9px);
    }
  }
  .pages {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    font-size: 12px;
    white-space: nowrap;
  }
  .zoom {
    display: inline-flex;
    align-items: center;
  }
  .pct {
    width: 58px;
    height: 30px;
    border-radius: 9px;
    background: transparent;
    font-size: 12.5px;
    font-weight: 600;
  }
  .pct:hover:not(:disabled) {
    background: var(--l-hover, color-mix(in srgb, var(--text) 8%, transparent));
  }
  .pct:disabled {
    opacity: 0.4;
  }
  .orb {
    position: relative;
    display: grid;
    place-items: center;
    width: 40px;
    height: 40px;
    flex: none;
    margin-right: 2px;
    border-radius: 50%;
    background: var(--accent-fill);
    color: var(--on-accent);
    box-shadow: 0 3px 12px color-mix(in srgb, var(--accent) 45%, transparent);
    transition: transform 0.18s cubic-bezier(0.3, 1.6, 0.5, 1);
  }
  .orb:hover {
    transform: scale(1.07);
  }
  .orb:active {
    transform: scale(0.94);
  }
  .orb.live.playing::after,
  .orb.live.playing::before {
    content: "";
    position: absolute;
    inset: 0;
    border-radius: 50%;
    box-shadow: 0 0 0 2px var(--accent);
    animation: ring 1.5s ease-out infinite;
  }
  .orb.live.playing::before {
    animation-delay: 0.75s;
  }
  @keyframes ring {
    from {
      opacity: 0.8;
    }
    to {
      opacity: 0;
      transform: scale(1.55);
    }
  }
  /* round the button (not .spin: that is app.css's small 13 px one, whose size would win here) */
  .halo {
    position: absolute;
    inset: -3px;
    border-radius: 50%;
    border: 2px solid var(--accent-text);
    border-right-color: transparent;
    animation: turn 0.8s linear infinite;
  }
  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
  .flip {
    display: grid;
    animation: flip 0.22s cubic-bezier(0.3, 1.5, 0.5, 1);
  }
  @keyframes flip {
    from {
      transform: scale(0.55);
      opacity: 0.2;
    }
  }
  .star.lit {
    color: #e8a800;
  }
  :global(:root[data-theme="dark"]) .star.lit {
    color: #ffd34d;
  }
  .burst {
    position: absolute;
    left: 50%;
    top: 50%;
    pointer-events: none;
  }
  .burst i {
    position: absolute;
    width: 4px;
    height: 4px;
    margin: -2px;
    border-radius: 50%;
    background: #ffd34d;
    animation: burst 0.6s cubic-bezier(0.1, 0.7, 0.3, 1) forwards;
  }
  .burst i:nth-child(2n) {
    background: var(--accent);
  }
  @keyframes burst {
    from {
      transform: rotate(var(--a)) translateY(-6px) scale(1.3);
    }
    to {
      transform: rotate(var(--a)) translateY(-25px) scale(0);
      opacity: 0.6;
    }
  }
  /* the narrower the bar, the fewer buttons: h1 goes first */
  @container (max-width: 820px) {
    .h1 {
      display: none;
    }
  }
  @container (max-width: 740px) {
    .h2 {
      display: none;
    }
  }
  @container (max-width: 640px) {
    .h3 {
      display: none;
    }
    .main {
      gap: 6px;
    }
  }
  @container (max-width: 560px) {
    .h4 {
      display: none;
    }
  }
  @container (max-width: 500px) {
    .h5 {
      display: none;
    }
  }
  @container (max-width: 380px) {
    .h6 {
      display: none;
    }
  }
</style>
