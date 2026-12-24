<script lang="ts">
  /** The settings, inside the window. Every change works at once. */
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import Select from "./Select.svelte";
  import Slider from "./Slider.svelte";
  import Switch from "./Switch.svelte";
  import UpdateCard from "./UpdateCard.svelte";
  import type { Pairs } from "./api";
  import { call, errorKey, on } from "./backend";
  import { seconds } from "./format";
  import type { Key } from "./i18n";
  import { ACCENTS, ACCENT_ORDER, DESIGNS, LANG_PREFS, THEME_MODES, langChoiceLabel } from "./prefs";
  import { SHEETS, store, type Sheet } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr, trf, tx } from "./tr";
  import { update } from "./update.svelte";

  const s = $derived(store.settings);
  const PAGE: Record<Sheet, { icon: string; key: Key }> = {
    general: { icon: "gear", key: "secGeneral" },
    view: { icon: "image", key: "secView" },
    video: { icon: "video", key: "secVideo" },
    live: { icon: "live", key: "secLive" },
    update: { icon: "update", key: "secUpdates" },
    about: { icon: "info", key: "secAbout" },
  };
  const THEME: Record<string, [Key, string]> = { system: ["themeSystem", "monitor"], dark: ["themeDark", "moon"], light: ["themeLight", "sun"] };
  const page = $derived(store.sheet ?? "general");
  const shut = () => (store.sheet = null);

  let openWith = $state(false);
  let devices = $state.raw<{ name: string; description: string }[]>([]);
  onMount(() => {
    void call<boolean>("open_with_list", {}).then((v) => (openWith = v)).catch(() => {});
    void call<{ name: string; description: string }[]>("film_devices").then((l) => (devices = Array.isArray(l) ? l : [])).catch(() => {});
    const off = on<{ done: number; of: number }>("pair", (e) => (pairing = e));
    return () => void off.then((f) => f());
  });
  async function toggleOpenWith(want: boolean) {
    openWith = await call<boolean>("open_with_list", { on: want }).catch(() => openWith);
    if (openWith !== want) store.say("error", "openWithFailed");
  }
  const outputs = $derived([
    { value: "auto", label: tr("deviceAuto") },
    ...devices.filter((d) => d.name !== "auto").map((d) => ({ value: d.name, label: d.description })),
  ]);

  let pairing = $state<{ done: number; of: number } | null>(null);
  let working = $state(false);
  let result = $state.raw<Pairs | null>(null);
  let wrong = $state("");
  async function pair() {
    [working, wrong, result, pairing] = [true, "", null, null];
    try {
      result = await call<Pairs | null>("pair_photos");
    } catch (e) {
      wrong = errorKey(e);
    }
    [working, pairing] = [false, null];
  }

  const checkLine = $derived.by((): { text: string; tone: string } | null => {
    switch (update.check) {
      case "upToDate":
        return { text: trf("upToDate", { v: update.status?.current ?? "" }), tone: "tone-ok" };
      case "failed":
        return { text: tr("checkFailed"), tone: "tone-bad" };
      case "dev":
        return { text: tr("devBuild"), tone: "" };
      default:
        return update.status?.updatedFrom ? { text: trf("updatedNote", { from: update.status.updatedFrom, to: update.status.current }), tone: "tone-ok" } : null;
    }
  });
</script>

{#snippet seg<T extends string>(label: string, value: T, all: [T, string, string?][], put: (v: T) => void)}
  <div class="seg" role="radiogroup" aria-label={label}>
    {#each all as [v, name, icon] (v)}<button class={{ on: value === v }} role="radio" aria-checked={value === v} onclick={() => put(v)}>{#if icon}<Icon name={icon} size={13} />&nbsp;{/if}{name}</button>{/each}
  </div>
{/snippet}

<div class="veil" role="presentation" onmousedown={(e) => e.target === e.currentTarget && shut()}>
  <div class="sheet" role="dialog" aria-modal="true" aria-label={tr("settings")}>
    <nav aria-label={tr("settings")}>
      <h2>{tr("settings")}</h2>
      {#each SHEETS as p (p)}
        <button class={{ on: page === p }} aria-current={page === p ? "page" : undefined} onclick={() => (store.sheet = p)}><Icon name={PAGE[p].icon} size={16} hued /><span>{tr(PAGE[p].key)}</span>{#if p === "update" && update.offer}<i class="dot"></i>{/if}</button>
      {/each}
      <span class="grow"></span>
      <p class="ver">Lumina {store.boot?.version ?? ""}</p>
    </nav>
    <button class="tool shut" aria-label={tr("close")} onclick={shut}><Icon name="x" size={17} /></button>

    {#key page}
      <div class="pages">
        {#if page === "general"}
          <section class="card">
            <h3 class="card-title"><Icon name="palette" size={15} />{tr("groupLook")}</h3>
            <div class="row col">
              <div class="lbl"><b>{tr("design")}</b><small>{tr("designHint")}</small></div>
              <div class="designs" role="radiogroup" aria-label={tr("design")}>
                {#each DESIGNS as d (d)}
                  <button class={["design", { on: store.design === d }]} role="radio" aria-checked={store.design === d} onclick={() => store.set({ design: d })}>
                    <span class={["mini", d]} aria-hidden="true"><i class="sky"></i><i class="hill"></i><i class="hill two"></i><i class="cap"></i><i class="low"></i></span>
                    <span class="dname">{#if store.design === d}<Icon name="check" size={13} />{/if}{tr(d === "glass" ? "designGlass" : "designNeu")}</span>
                  </button>
                {/each}
              </div>
            </div>
            <div class="row"><div class="lbl"><b>{tr("theme")}</b></div>{@render seg(tr("theme"), s.theme, THEME_MODES.map((m) => [m, tr(THEME[m][0]), THEME[m][1]]), (theme) => store.set({ theme }))}</div>
            <div class="row col">
              <div class="lbl"><b>{tr("accent")}</b></div>
              <div class="swatches" role="radiogroup" aria-label={tr("accent")}>
                {#each ACCENT_ORDER as a (a)}
                  <button class={["sw", { on: store.accent === a }]} role="radio" aria-checked={store.accent === a} aria-label={tr(`accent_${a}` as Key)} style:--c={ACCENTS[a][store.theme].accent} onclick={() => store.set({ accent: a })} {@attach tip(() => tr(`accent_${a}` as Key))}>{#if store.accent === a}<Icon name="check" size={14} />{/if}</button>
                {/each}
              </div>
            </div>
            <div class="row"><div class="lbl"><b>{tr("language")}</b></div><div class="pick"><Select value={s.lang} choices={LANG_PREFS.map((l) => ({ value: l, label: langChoiceLabel(l, tr("langAuto"), store.systemLang) }))} label={tr("language")} onchange={(lang) => store.set({ lang })} /></div></div>
          </section>
          <section class="card">
            <h3 class="card-title"><Icon name="monitor" size={15} />{tr("groupSystem")}</h3>
            <div class="row"><div class="lbl"><b>{tr("defaultViewer")}</b><small>{tr("defaultViewerHint")}</small></div><button class="btn" onclick={() => store.outside("default_apps")}><Icon name="external" size={15} />{tr("openSettings")}</button></div>
            <Switch checked={openWith} label={tr("openWithList")} hint={tr("openWithListHint")} onchange={toggleOpenWith} />
          </section>
          <section class="card">
            <div class="row"><div class="lbl"><b>{tr("groupReset")}</b><small>{tr("resetHint")}</small></div><button class="btn" onclick={() => (store.dialog = { kind: "reset" })}><Icon name="undo" size={15} />{tr("resetSettings")}</button></div>
          </section>
        {:else if page === "view"}
          <section class="card">
            <h3 class="card-title"><Icon name="cursor" size={15} />{tr("groupMouse")}</h3>
            <div class="row"><div class="lbl"><b>{tr("wheelDoes")}</b><small>{tr("wheelHint")}</small></div>{@render seg(tr("wheelDoes"), s.wheel, [["zoom", tr("wheelZoom")], ["files", tr("wheelFiles")]], (wheel) => store.set({ wheel }))}</div>
            <div class="row"><div class="lbl"><b>{tr("openIn")}</b></div>{@render seg(tr("openIn"), s.open_in, [["new", tr("openInNewW")], ["same", tr("openInSame")]], (open_in) => store.set({ open_in }))}</div>
          </section>
          <section class="card">
            <h3 class="card-title"><Icon name="image" size={15} />{tr("groupBrowse")}</h3>
            <Switch checked={s.wrap} label={tr("wrapAround")} onchange={(wrap) => store.set({ wrap })} />
            <Switch checked={s.keep_zoom} label={tr("keepZoom")} hint={tr("keepZoomHint")} onchange={(keep_zoom) => store.set({ keep_zoom })} />
            <div class="row"><div class="lbl"><b>{tr("transparentIs")}</b></div>{@render seg(tr("transparentIs"), s.transparency, [["stage", tr("transStage")], ["checks", tr("transChecks")]], (transparency) => store.set({ transparency }))}</div>
          </section>
          <section class="card">
            <h3 class="card-title"><Icon name="slides" size={15} />{tr("groupSlides")}</h3>
            <div class="row"><div class="lbl"><b>{tr("slideEvery")}</b></div><div class="pick"><Slider value={s.slide_seconds} min={1} max={30} step={0.5} label={tr("slideEvery")} text={(v) => seconds(v, store.lang)} onchange={(slide_seconds) => store.set({ slide_seconds })} /></div></div>
            <Switch checked={s.slide_drift !== false} label={tr("slideDrift")} hint={tr("slideDriftHint")} onchange={(slide_drift) => store.set({ slide_drift })} />
            <Switch checked={s.slide_shuffle} label={tr("slideShuffle")} onchange={(slide_shuffle) => store.set({ slide_shuffle })} />
          </section>
        {:else if page === "video"}
          <section class="card">
            <h3 class="card-title"><Icon name="play" size={15} />{tr("groupPlay")}</h3>
            <Switch checked={s.autoplay_once} label={tr("autoplay")} onchange={(autoplay_once) => store.set({ autoplay_once })} />
            <Switch checked={s.resume_video} label={tr("resume")} hint={tr("resumeHint")} onchange={(resume_video) => store.set({ resume_video })} />
            <Switch checked={s.loop_video} label={tr("loop")} onchange={(loop_video) => store.set({ loop_video })} />
          </section>
          {#if devices.length}
            <section class="card">
              <h3 class="card-title"><Icon name="sound" size={15} />{tr("sound")}</h3>
              <div class="row"><div class="lbl"><b>{tr("device")}</b></div><div class="pick wide"><Select value={s.audio_device || "auto"} choices={outputs} label={tr("device")} onchange={(v) => store.filmDo("device", v)} /></div></div>
            </section>
          {/if}
          <section class="card">
            <h3 class="card-title"><Icon name="keyboard" size={15} />{tr("arrowKeys")}</h3>
            <p class="hint">{tr("arrowKeysHint")}</p>
            <div class="row"><div class="caps"><kbd>←</kbd><kbd>→</kbd><span></span><kbd>Shift</kbd><kbd>←</kbd><kbd>→</kbd><span></span><kbd>A</kbd><kbd>D</kbd></div><button class="btn sm" onclick={() => (store.dialog = { kind: "shortcuts" })}>{tr("shortcuts")}</button></div>
          </section>
        {:else if page === "live"}
          <section class="card">
            <h3 class="card-title"><Icon name="play" size={15} />{tr("livePlays")}</h3>
            <p class="hint">{tr("livePlaysHint")}</p>
            <Switch checked={s.autoplay_once} label={tr("autoplay")} onchange={(autoplay_once) => store.set({ autoplay_once })} />
          </section>
          <section class="card">
            <h3 class="card-title"><Icon name="live" size={15} />{tr("groupPair")}</h3>
            <p class="hint">{tr("pairHint")}</p>
            <div class="row">
              <div class="lbl" aria-live="polite">
                {#if working && pairing}
                  <small>{trf("pairWorking", { n: pairing.done, of: pairing.of })}</small>
                  <span class="prog"><i style:width="{(pairing.done / Math.max(1, pairing.of)) * 100}%"></i></span>
                {:else if wrong}<small class="tone-bad">{tx(wrong)}</small>
                {:else if result}
                  {#if result.paired.length}<b class="tone-ok">{trf("pairDone", { n: result.paired.length })}</b>{#each result.paired.slice(0, 5) as [photo, film] (film)}<small>{film} → {photo}</small>{/each}
                  {:else}<small>{trf("pairNone", { photos: result.photos, films: result.films, already: result.already })}</small>{/if}
                  {#if result.failed.length}<small class="tone-warn">{trf("pairFailed", { n: result.failed.length })}</small>{/if}
                {/if}
              </div>
              {#if working}<button class="btn" onclick={() => call("pair_stop")}>{tr("cancel")}</button>{:else}<button class="btn" onclick={pair}><Icon name="folder" size={15} />{tr("pairStart")}</button>{/if}
            </div>
          </section>
        {:else if page === "update"}
          {#if update.offer}<UpdateCard leave={() => (store.sheet = null)} />{/if}
          <section class="card">
            <h3 class="card-title"><Icon name="update" size={15} />{tr("groupUpdates")}</h3>
            <div class="row">
              <div class="lbl"><b>{trf("aboutVersion", { v: update.status?.current ?? store.boot?.version ?? "" })}</b>{#if checkLine}<small class={checkLine.tone}>{checkLine.text}</small>{/if}</div>
              <button class="btn" disabled={update.check === "checking"} onclick={() => update.checkNow()}><span class={{ spin: update.check === "checking" }}><Icon name="refresh" size={15} /></span>{tr(update.check === "checking" ? "checking" : "checkUpdates")}</button>
            </div>
            <Switch checked={s.auto_update_check} label={tr("autoCheck")} onchange={(auto_update_check) => store.set({ auto_update_check })} />
            <Switch checked={s.auto_update_install} disabled={!s.auto_update_check} label={tr("autoInstall")} hint={tr("autoInstallHint")} onchange={(auto_update_install) => store.set({ auto_update_install })} />
          </section>
        {:else}
          <section class="card about">
            <span class="biglogo" aria-hidden="true"><Icon name="logo" size={46} /></span>
            <h1>Lumina</h1>
            <p class="sub">{tr("appSub")}</p>
            <p class="muted">{trf("aboutVersion", { v: store.boot?.version ?? "" })}</p>
            <p class="desc">{tr("aboutText")}</p>
            <div class="btns">
              <button class="btn" onclick={() => store.cmd("link", { url: "https://macik.com.tr" })}><Icon name="globe" size={15} />{tr("aboutWebsite")}</button>
              <button class="btn" onclick={() => store.cmd("link", { url: "https://github.com/Aseloth99/lumina" })}><Icon name="external" size={15} />{tr("aboutSource")}</button>
              <button class="btn" onclick={() => (store.dialog = { kind: "shortcuts" })}><Icon name="keyboard" size={15} />{tr("shortcuts")}</button>
            </div>
            <p class="hint">{tr("aboutLicense")}</p>
          </section>
        {/if}
      </div>
    {/key}
  </div>
</div>

<style>
  .veil {
    position: fixed;
    inset: var(--win-margin);
    border-radius: var(--win-radius);
    z-index: 40;
    display: grid;
    place-items: center;
    padding: 18px;
    background: rgba(0, 0, 0, 0.42);
    animation: appear 0.16s;
  }
  .sheet {
    position: relative;
    display: flex;
    width: min(860px, 100%);
    height: min(640px, 100%);
    border-radius: 22px;
    overflow: hidden;
    background: var(--bg);
    box-shadow: 0 24px 70px rgba(0, 0, 0, 0.5);
    animation: rise 0.26s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  nav {
    width: 206px;
    flex: none;
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 20px 12px 14px 14px;
  }
  h2 {
    font-size: 17px;
    font-weight: 700;
    padding: 0 12px 12px;
  }
  nav button {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 38px;
    padding: 0 12px;
    border-radius: 12px;
    background: transparent;
    color: var(--muted);
    font-weight: 600;
    text-align: left;
    transition:
      color 0.15s,
      box-shadow 0.15s;
  }
  nav button:hover:not(.on) {
    color: var(--text);
  }
  nav button.on {
    color: var(--text);
    box-shadow: var(--raised-sm);
    background: var(--bg);
  }
  :global(:root[data-style="glass"]) nav button.on {
    background: var(--g-card);
  }
  nav button.on :global(svg) {
    color: var(--accent-text);
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    margin-left: auto;
  }
  .grow {
    flex: 1;
  }
  .ver {
    font-size: 11.5px;
    color: var(--muted);
    padding: 0 12px;
  }
  .shut {
    position: absolute;
    right: 12px;
    top: 12px;
    z-index: 2;
    color: var(--muted);
  }
  .pages {
    flex: 1;
    min-width: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 18px;
    padding: 54px 22px 26px 14px;
    animation: slide 0.22s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  @keyframes slide {
    from {
      opacity: 0;
      transform: translateX(10px);
    }
  }
  .card {
    gap: 2px;
    flex: none;
  }
  .card-title {
    margin-bottom: 4px;
  }
  .card > :global(label.row) {
    padding: 7px 0;
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 9px 0;
  }
  .row.col {
    flex-direction: column;
    align-items: stretch;
    flex-wrap: nowrap;
  }
  .lbl {
    flex: 1 1 190px;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .col .lbl {
    flex: none;
  }
  .lbl b {
    font-size: 13px;
    font-weight: 600;
  }
  .lbl small {
    font-size: 12px;
    color: var(--muted);
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
  .lbl small.tone-ok {
    color: var(--ok-text);
  }
  .lbl small.tone-bad {
    color: var(--bad-text);
  }
  .lbl small.tone-warn {
    color: var(--warn-text);
  }
  .seg button {
    display: inline-flex;
    align-items: center;
  }
  .pick {
    width: 230px;
  }
  .pick.wide {
    width: 280px;
  }
  .designs {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
    margin-top: 6px;
  }
  .design {
    padding: 8px 8px 10px;
    border-radius: 16px;
    background: transparent;
    display: flex;
    flex-direction: column;
    gap: 8px;
    box-shadow: var(--raised-sm);
    transition: box-shadow 0.15s;
  }
  .design.on {
    box-shadow:
      var(--inset-sm),
      0 0 0 2px var(--accent);
  }
  .dname {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    font-size: 12.5px;
    font-weight: 600;
  }
  .dname :global(svg) {
    color: var(--accent-text);
  }
  /* a tiny Lumina: a landscape and its bars */
  .mini {
    position: relative;
    display: block;
    height: 96px;
    border-radius: 11px;
    overflow: hidden;
    background: #d9d9d9;
  }
  :global(:root[data-theme="dark"]) .mini {
    background: #2a2a2a;
  }
  .mini i {
    position: absolute;
  }
  .sky {
    inset: 0;
    background: linear-gradient(#f7b267, #f4845f 55%, #7b4b94);
  }
  .hill {
    left: -10%;
    right: 30%;
    bottom: -34px;
    height: 74px;
    border-radius: 50%;
    background: #35385f;
  }
  .hill.two {
    left: 32%;
    right: -20%;
    bottom: -44px;
    background: #232544;
  }
  .neumorphic .sky {
    inset: 15px 9px 25px;
    border-radius: 7px;
  }
  .neumorphic .hill {
    clip-path: inset(0 0 59px 19px);
  }
  .neumorphic .hill.two {
    clip-path: inset(0 40px 69px 0);
  }
  .cap,
  .low {
    left: 50%;
    transform: translateX(-50%);
    border-radius: 7px;
  }
  .cap {
    top: 6px;
    width: 58px;
    height: 10px;
  }
  .low {
    bottom: 7px;
    width: 112px;
    height: 15px;
  }
  .glass .cap,
  .glass .low {
    background: linear-gradient(rgba(255, 255, 255, 0.42), rgba(255, 255, 255, 0.28));
    box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.5);
  }
  .neumorphic .cap {
    top: 4px;
    height: 7px;
    background: color-mix(in srgb, var(--text) 22%, transparent);
  }
  .neumorphic .low {
    bottom: 5px;
    background: var(--bg);
    box-shadow:
      2px 2px 5px rgba(0, 0, 0, 0.35),
      -2px -2px 5px rgba(255, 255, 255, 0.2);
  }
  .swatches {
    display: flex;
    flex-wrap: wrap;
    gap: 11px;
    padding: 6px 2px 2px;
  }
  .sw {
    width: 30px;
    height: 30px;
    padding: 0;
    display: grid;
    place-items: center;
    border-radius: 50%;
    background: var(--c);
    color: #fff;
    box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.15);
    transition: transform 0.18s cubic-bezier(0.3, 1.7, 0.5, 1);
  }
  .sw :global(svg) {
    filter: drop-shadow(0 0 1.5px rgba(0, 0, 0, 0.7));
  }
  .sw:hover {
    transform: scale(1.12);
  }
  .sw.on {
    box-shadow:
      0 0 0 2.5px var(--bg),
      0 0 0 4.5px var(--c);
  }
  .caps {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 5px;
  }
  .caps span {
    width: 10px;
  }
  .caps kbd {
    font: inherit;
    font-size: 12px;
    font-weight: 650;
    min-width: 27px;
    height: 27px;
    padding: 0 8px;
    display: grid;
    place-items: center;
    border-radius: 8px;
    box-shadow: var(--raised-sm);
  }
  .prog {
    height: 6px;
    border-radius: 3px;
    box-shadow: var(--inset-sm);
    overflow: hidden;
  }
  .prog i {
    display: block;
    height: 100%;
    background: var(--accent);
    transition: width 0.2s;
  }
  .spin {
    display: grid;
    animation: turn 0.8s linear infinite;
  }
  .btn span {
    display: grid;
  }
  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
  .about {
    align-items: center;
    text-align: center;
    gap: 7px;
    padding: 28px;
  }
  .biglogo {
    display: grid;
    place-items: center;
    width: 92px;
    height: 92px;
    border-radius: 28px;
    color: var(--accent-text);
    box-shadow: var(--raised);
    margin-bottom: 8px;
  }
  h1 {
    font-size: 23px;
  }
  .sub {
    font-weight: 600;
  }
  .desc {
    max-width: 420px;
    line-height: 1.5;
    padding: 6px 0;
  }
  .btns {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 10px;
    padding: 6px 0 8px;
  }
  @media (max-width: 700px) {
    nav {
      width: 60px;
      padding: 20px 8px;
    }
    nav span:not(.grow),
    nav h2,
    .ver {
      display: none;
    }
    nav button {
      justify-content: center;
      padding: 0;
    }
  }
</style>
