<script lang="ts">
  /** The window. The picture is not here: the canvas under the page draws it, where setSpace() tells it to. */
  import { onMount, untrack } from "svelte";
  import "../app.css";
  import "../glass.css";
  import CropBar from "#lib/CropBar.svelte";
  import CropFrame from "#lib/CropFrame.svelte";
  import Details from "#lib/Details.svelte";
  import Dialogs from "#lib/Dialogs.svelte";
  import Dock from "#lib/Dock.svelte";
  import EditPanel from "#lib/EditPanel.svelte";
  import Gallery from "#lib/Gallery.svelte";
  import Icon from "#lib/Icon.svelte";
  import MarkBar from "#lib/MarkBar.svelte";
  import MarkLayer from "#lib/MarkLayer.svelte";
  import Menu from "#lib/Menu.svelte";
  import SettingsSheet from "#lib/SettingsSheet.svelte";
  import StartPage from "#lib/StartPage.svelte";
  import TextLayer from "#lib/TextLayer.svelte";
  import NoticeBar from "#lib/NoticeBar.svelte";
  import Toast from "#lib/Toast.svelte";
  import Tooltip from "#lib/Tooltip.svelte";
  import TopBar from "#lib/TopBar.svelte";
  import { escape, run } from "#lib/actions.ts";
  import { call } from "#lib/backend.ts";
  import { actionOf, type Place } from "#lib/keys.ts";
  import { marking } from "#lib/marking.svelte.ts";
  import { pictureRows, startRows } from "#lib/menus.ts";
  import { applyLook } from "#lib/prefs.ts";
  import { calm } from "#lib/calm.ts";
  import { again, pane, setSpace, type Space } from "#lib/stage.svelte.ts";
  import { store } from "#lib/store.svelte.ts";
  import { tr, tx } from "#lib/tr.ts";
  import { ui } from "#lib/ui.svelte.ts";
  import { update } from "#lib/update.svelte.ts";
  import { mouseBack, noBrowserMenu } from "#lib/pagekeys.ts";

  onMount(() => {
    noBrowserMenu();
    mouseBack();
    calm();
    const oops = (e: ErrorEvent | PromiseRejectionEvent) => {
      const what = "reason" in e ? e.reason : (e.error ?? e.message);
      void call("page_error", { text: String((what as Error)?.stack ?? what).slice(0, 800) }).catch(() => {});
    };
    window.addEventListener("error", oops);
    window.addEventListener("unhandledrejection", oops);
    void store.init().then(() => {
      again();
      ui.wake();
      void update.start().then(() => {
        const u = update.status;
        if (u?.updatedFrom && store.boot?.n === 1) store.say("success", "updated_to", { arg: u.current });
      });
    });
    return () => {
      window.removeEventListener("error", oops);
      window.removeEventListener("unhandledrejection", oops);
    };
  });

  $effect(() => {
    if (!store.ready) return;
    applyLook(document.documentElement, store.theme, store.design, store.accent);
    document.documentElement.lang = store.lang;
    document.documentElement.classList.toggle("calm", store.calm);
    again();
  });

  // ------------------------------------------------------------------------------------------------- the space
  const m = $derived(ui.margin);
  const glass = $derived(store.design === "glass");
  const start = $derived(store.ready && !store.now && !store.state?.count);
  /** In full screen the bars float and go; the picture keeps clear of them only while they are needed. */
  const working = $derived(!!store.desk || !!store.crop);
  const space = $derived.by((): Space => {
    const side = ui.side ? ui.wide + 10 : 0;
    const edge = { edge: m, round: m ? 14 : 0 };
    if (store.full && !working) return { left: 0, top: 0, right: 0, bottom: 0, radius: 0, in_left: 0, in_top: 0, in_right: side, in_bottom: 0, ...edge };
    if (glass || store.full) return { left: m, top: m, right: m, bottom: m, radius: m ? 14 : 0, in_left: 0, in_top: 52, in_right: side, in_bottom: ui.dockH + 20, ...edge };
    return { left: m + 10, top: m + 50, right: m + 10 + side, bottom: m + ui.dockH + 20, radius: 14, in_left: 0, in_top: 0, in_right: 0, in_bottom: 0, ...edge };
  });
  let first = true;
  let before = { w: 0, h: 0 };
  $effect(() => {
    // the window itself changes its size at once; only what happens inside of it glides
    const sized = before.w !== ui.w || before.h !== ui.h;
    before = { w: ui.w, h: ui.h };
    setSpace(space, !first && !sized);
    first = false;
  });
  /** Where the picture may be, for the mouse. */
  const box = $derived({ left: space.left, top: space.top, width: ui.w - space.left - space.right, height: ui.h - space.top - space.bottom });
  /** The middle of what is free beside the panel. */
  const middle = $derived((ui.w - (ui.side && !store.gallery ? ui.wide + 10 : 0)) / 2);
  const lower = $derived(ui.hidden ? m + 26 : m + ui.dockH + 26);

  // -------------------------------------------------------------------------------------------------- the mouse
  let hold: { x: number; y: number; at: number; pan: boolean; moved: boolean; id: number } | null = null;
  let trail: { x: number; y: number; t: number }[] = [];
  let shift = { x: 0, y: 0 };
  let sent = 0;
  let clickTimer: ReturnType<typeof setTimeout> | undefined;
  let clicked = 0;
  let grabbing = $state(false);

  function down(e: PointerEvent) {
    if (e.button === 1) {
      e.preventDefault();
      return store.look(store.view?.mode === "fit" ? "actual" : "fit");
    }
    if (e.button !== 0) return;
    void call("view", { what: "stop" });
    hold = { x: e.clientX, y: e.clientY, at: performance.now(), pan: !!store.view?.canPan, moved: false, id: e.pointerId };
    trail = [];
  }
  function move(e: PointerEvent) {
    ui.wake();
    if (!hold) return;
    if (!hold.moved) {
      if (Math.hypot(e.clientX - hold.x, e.clientY - hold.y) < 6) return;
      hold.moved = true;
      if (!hold.pan) {
        hold = null;
        // a picture that is seen whole cannot be moved: the window goes along instead
        if (!store.full) store.win("drag");
        return;
      }
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      grabbing = true;
    }
    shift = { x: shift.x + e.clientX - hold.x, y: shift.y + e.clientY - hold.y };
    [hold.x, hold.y] = [e.clientX, e.clientY];
    trail.push({ x: e.clientX, y: e.clientY, t: e.timeStamp });
    if (trail.length > 12) trail.shift();
    if (!sent) sent = requestAnimationFrame(pan);
  }
  function pan() {
    sent = 0;
    if (!shift.x && !shift.y) return;
    void call("view", { what: "pan", ...shift });
    shift = { x: 0, y: 0 };
  }
  function up(e: PointerEvent) {
    const h = hold;
    hold = null;
    grabbing = false;
    if (!h || e.button !== 0) return;
    if (h.moved) {
      pan();
      const last = trail.filter((p) => e.timeStamp - p.t < 90);
      const [a, b] = [last[0], last[last.length - 1]];
      if (a && b && b.t > a.t) void call("view", { what: "throw", x: ((b.x - a.x) / (b.t - a.t)) * 1000, y: ((b.y - a.y) / (b.t - a.t)) * 1000 });
      return;
    }
    click();
  }
  function click() {
    const now = performance.now();
    const twice = now - clicked < 350;
    clicked = twice ? 0 : now;
    clearTimeout(clickTimer);
    if (store.desk || store.words) return;
    const film = store.now?.kind === "film" && !!store.film?.open;
    if (twice) {
      // the first click of the two had started or stopped the film already
      if (film) store.playPause();
      return store.win("full");
    }
    if (film) store.playPause();
    else if (store.now?.live) clickTimer = setTimeout(() => store.playPause(), 280);
  }
  /** The word over the picture: it comes and goes once, however often it changes meanwhile. */
  const pop = (_: Element) => ({ duration: 170, css: (t: number) => `opacity:${t}` + (store.calm ? "" : `;transform:translate(-50%,-50%) scale(${0.86 + 0.14 * t * (2 - t)})`) });
  let notches = 0;
  function wheel(e: WheelEvent) {
    e.preventDefault();
    ui.wake();
    if (store.marking || !store.view) return;
    const step = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaY;
    // two fingers on a touch pad come as small steps with Ctrl
    if (e.ctrlKey && Math.abs(step) < 50) return store.zoom(Math.exp(-step * 0.011), e.clientX, e.clientY);
    if ((store.settings.wheel === "files") !== e.ctrlKey && !store.desk) {
      notches += step / 100;
      const whole = Math.trunc(notches);
      if (whole) {
        notches -= whole;
        store.go(Math.sign(whole));
      }
      return;
    }
    if (step) store.zoom(1.18 ** (-step / 100), e.clientX, e.clientY);
  }
  $effect(() => {
    if (store.view) store.zoomed();
  });

  function drag(e: MouseEvent) {
    // the empty parts of the upper row
    if (e.button || (e.target as HTMLElement).closest("button, input")) return;
    if (e.detail === 2) store.win(store.full ? "window" : "maximize");
    else if (e.detail === 1 && !store.full) store.win("drag");
  }

  // ----------------------------------------------------------------------------------------------- the keyboard
  const place = $derived<Place>(store.gallery ? "gallery" : store.crop ? "crop" : store.marking ? "marks" : store.desk ? "edit" : "view");
  function key(e: KeyboardEvent) {
    // the web's own keys (reload, find, print, zoom) have no place here, also not behind a question
    const typed = (e.target as HTMLElement).matches?.("input:not([type=range]), textarea, [contenteditable=true]");
    if (/^F\d/.test(e.key) || (e.ctrlKey && !(typed && /^[acvxyz]$/i.test(e.key)) && !/^(Arrow|Home|End|Backspace|Delete)/.test(e.key))) e.preventDefault();
    if (store.dialog || store.menu) return;
    const el = e.target as HTMLElement;
    if (store.sheet) {
      if (e.key === "Escape" || (e.ctrlKey && e.key === ",")) (e.preventDefault(), (store.sheet = null));
      return;
    }
    if (typed) return;
    if ((e.key === " " || e.key === "Enter") && el.matches?.("button:focus-visible, a")) return;
    if (e.ctrlKey || e.altKey || e.key === " " || e.key.startsWith("Arrow") || e.key.startsWith("Page")) e.preventDefault();
    if (store.marking && marking.key(e)) return void e.preventDefault();
    const a = actionOf({ key: e.key, ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey, alt: e.altKey }, place);
    if (!a) return;
    if (e.repeat && !["left", "right", "previous", "next", "seekBack", "seekForward", "frameBack", "frameForward", "louder", "quieter", "zoomIn", "zoomOut", "undo", "redo"].includes(a)) return;
    if (a === "escape") return escape();
    if (a === "before") return store.desk ? store.showBefore(true) : undefined;
    run(a, e.repeat, e.shiftKey);
  }
  function keyUp(e: KeyboardEvent) {
    if (e.key.toLowerCase() === "o") store.showBefore(false);
  }

  // ----------------------------------------------------------------------------------------------- the slideshow
  const sliding = $derived(store.slide.on);
  const slideId = $derived(store.slide.on ? `${store.slide.seq}|${store.now?.id ?? 0}` : "");
  /** The photo is there, or the film runs. */
  const seen = $derived(!!store.view && (store.now?.kind !== "film" || !!store.film?.open || !!store.now?.error));
  const slideMs = $derived((Number(store.settings.slide_seconds) || 3.5) * 1000);
  $effect(() => {
    if (!slideId || !(seen || store.now?.error)) return;
    const film = store.now?.kind === "film" && !store.now.error;
    if (film) {
      const f = store.film;
      if (f?.paused && !f.ended && !f.at) void store.filmDo("play");
      // a film in a loop never ends by itself
      if (!f?.loop) return;
      const t = setTimeout(() => store.nextSlide(), Math.max(1, f.length) * 1000);
      return () => clearTimeout(t);
    }
    if (store.settings.slide_drift) void call("view", { what: "drift", value: slideMs / 1000 + 0.4, x: (store.now?.id ?? 0) % 4 });
    const t = setTimeout(() => store.nextSlide(), slideMs);
    return () => clearTimeout(t);
  });
  $effect(() => {
    if (!sliding) return;
    const t = setTimeout(() => ui.hush(), 1200);
    return () => clearTimeout(t);
  });
  // nothing changes behind a question; one about a file goes with the file
  $effect(() => {
    const d = store.dialog;
    if (d || store.sheet) untrack(() => store.stopSlides());
    if (d && "of" in d && d.of && store.now?.path !== d.of) store.dialog = null;
  });
  $effect(() => {
    if (!store.full) ui.bars = true;
    untrack(() => ui.wake());
  });

  // --------------------------------------------------------------------------------------------------- waiting
  let slow = $state(false);
  const waits = $derived(!!store.now && !store.view && !store.now.error && store.now.kind !== "film");
  $effect(() => {
    slow = false;
    if (!waits) return;
    const t = setTimeout(() => (slow = true), 400);
    return () => clearTimeout(t);
  });
  const STRIPS = ["n", "s", "w", "e", "nw", "ne", "sw", "se"];
</script>

<svelte:window bind:innerWidth={ui.w} bind:innerHeight={ui.h} onkeydown={key} onkeyup={keyUp} onblur={() => store.showBefore(false)} oncontextmenu={(e) => !(e.target as HTMLElement).matches("input, textarea") && e.preventDefault()} />

<!-- buttons do not take the keyboard from the picture when they are clicked -->
<div
  class={["main-window", { docked: !m, full: store.full, hush: ui.hidden, start, blurred: store.state && !store.state.focus }]}
  role="presentation"
  onmousedown={(e) => (e.target as HTMLElement).closest("button") && !(e.target as HTMLElement).closest(".dialog, .sheet") && e.preventDefault()}
  onauxclick={(e) => {
    if (store.dialog || store.sheet || store.menu) return; // (mouseBack closes these)
    if (store.gallery) return e.button === 3 ? store.toggleGallery(false) : undefined;
    if (e.button === 3) store.go(-1);
    else if (e.button === 4) store.go(1);
  }}
>
  {#if store.ready}
    {#if start}
      <div class="ground" role="presentation" onmousedown={drag} oncontextmenu={(e) => ui.menu(startRows(), e)}><StartPage /></div>
    {:else if !store.gallery}
      <div
        class={["stage", { can: store.view?.canPan, grabbing }]}
        role="presentation"
        style:left="{box.left}px"
        style:top="{box.top}px"
        style:width="{box.width}px"
        style:height="{box.height}px"
        style:border-radius="{space.radius}px"
        onpointerdown={down}
        onpointermove={move}
        onpointerup={up}
        onpointercancel={() => ((hold = null), (grabbing = false))}
        onwheel={wheel}
        oncontextmenu={(e) => !store.marking && !store.crop && ui.menu(pictureRows(), e)}
      ></div>
      {#if !glass && !store.full}<div class="sunk" style:left="{space.left}px" style:top="{space.top}px" style:right="{space.right}px" style:bottom="{space.bottom}px"></div>{/if}

      {#if store.now?.error}
        <div class="broken" style:left="{middle}px">
          <Icon name="warning" size={30} />
          <b>{store.now.name}</b>
          <p>{tx(store.now.error[0])}</p>
          <div><button class="btn" onclick={() => store.outside("open_with")}><Icon name="external" size={15} />{tr("openWith")}</button><button class="btn" onclick={() => run("explorer")}><Icon name="folder" size={15} />{tr("showInExplorer")}</button></div>
        </div>
      {:else if slow || store.reading || (store.desk && store.desk.what === "marks" && !store.desk.ready)}
        <div class="wait" style:left="{middle}px"><i></i>{#if store.reading}{tr("reading")}{:else if store.desk}{tr("loadingFull")}{/if}</div>
      {:else if store.film?.soundOnly}
        <div class={["disc", { still: store.film.paused }]} style:left="{middle}px" aria-hidden="true"><Icon name="music" size={62} /></div>
      {/if}

      {#if store.words && !store.desk}<TextLayer />{/if}
      {#if store.crop}<CropFrame />{:else if store.marking}<MarkLayer />{/if}

      <div class="lower" style:left="{m + 12}px" style:right="{m + 12 + (ui.side ? ui.wide + 10 : 0)}px" style:bottom="{m + 10}px">
        {#if store.crop}<CropBar />{:else if store.marking}<MarkBar />{:else}<Dock />{/if}
      </div>

      {#if ui.side}
        <aside class="bar side" style:top="{m + 52}px" style:right="{m + 10}px" style:bottom="{m + 10}px" style:width="{ui.wide}px" {@attach pane(18)}>
          {#if store.editing}<EditPanel />{:else}<Details />{/if}
        </aside>
      {/if}
    {/if}

    {#if store.gallery}
      <div class="over"><Gallery /></div>
    {/if}

    <div class={["upper", { solo: store.gallery }]} role="presentation" onmousedown={drag} style:left="{m + 10}px" style:right="{m + 10}px" style:top="{m}px"><TopBar /></div>

    <NoticeBar top={m + 58} {middle} />

    {#if store.osd && !store.gallery}
      <div class="osd" style:left="{middle}px" aria-live="polite" transition:pop>{#if store.osd.icon}<Icon name={store.osd.icon} size={19} />{/if}<span class="num">{store.osd.text}</span></div>
    {/if}
    {#if store.slide.on && slideId && store.now?.kind !== "film"}
      {#key slideId}<svg class="ring" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><circle class="go" cx="12" cy="12" r="9" pathLength="1" style:animation-duration="{slideMs}ms" /></svg>{/key}
    {/if}
    {#if store.dropping > 0}
      <div class="drop"><span><Icon name="download" size={34} /><b>{tr("dropHere")}</b></span></div>
    {/if}
    {#if store.sheet}<SettingsSheet />{/if}
    {#if store.dialog}{#key store.dialog.kind}<Dialogs />{/key}{/if}
  {/if}
</div>

<Toast bottom={store.gallery ? m + 58 : lower} {middle} />
{#if store.menu}{#key store.menu}<Menu rows={store.menu.rows} x={store.menu.x} y={store.menu.y} from={store.menu.from} onclose={() => (store.menu = null)} />{/key}{/if}
<Tooltip />

{#if m}
  <!-- the edges of the window -->
  {#each STRIPS as s (s)}<div class={["edge", s]} role="presentation" onmousedown={(e) => !e.button && store.win(s)}></div>{/each}
{/if}

<style>
  .main-window {
    position: fixed;
    inset: var(--win-margin);
    border-radius: var(--win-radius);
    box-shadow: var(--win-shadow);
    outline: none;
  }
  /* a thin line where the window meets a desktop of the same colour */
  .main-window:not(.docked)::after {
    content: "";
    position: absolute;
    inset: 0;
    border-radius: inherit;
    box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.09);
    pointer-events: none;
    z-index: 1;
  }
  .hush,
  .hush * {
    cursor: none !important;
  }
  .ground,
  .over {
    position: fixed;
    inset: var(--win-margin);
    border-radius: var(--win-radius);
    overflow: hidden;
  }
  .ground {
    background: var(--bg);
  }
  :global(:root[data-style="glass"]) .ground {
    background: var(--g-scene);
  }
  .over {
    z-index: 12;
  }
  .stage {
    position: fixed;
    touch-action: none;
  }
  .stage.can {
    cursor: grab;
  }
  .stage.grabbing {
    cursor: grabbing;
  }
  /* the well the picture lies in */
  .sunk {
    position: fixed;
    border-radius: 14px;
    pointer-events: none;
    box-shadow:
      inset 2px 3px 9px rgba(0, 0, 0, 0.38),
      inset -1px -1px 3px rgba(255, 255, 255, 0.06),
      0 0 0 1px color-mix(in srgb, var(--lo) 60%, transparent),
      1px 1px 1px 1px color-mix(in srgb, var(--hi) 80%, transparent);
  }
  .upper {
    position: fixed;
    z-index: 20;
    padding-top: 8px;
    height: 48px;
    transition: transform 0.26s cubic-bezier(0.2, 0.8, 0.3, 1);
  }
  .lower {
    position: fixed;
    z-index: 15;
    pointer-events: none;
    transition: transform 0.26s cubic-bezier(0.2, 0.8, 0.3, 1);
  }
  .hush .upper {
    transform: translateY(-64px);
  }
  .hush .lower {
    transform: translateY(calc(100% + 30px));
  }
  .upper.solo {
    z-index: 21;
  }
  /* in the gallery the upper row is a part of it */
  .upper.solo :global(.bar) {
    background: transparent;
    box-shadow: none;
  }
  .side {
    position: fixed;
    z-index: 14;
    overflow: hidden;
    animation: come 0.28s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  @keyframes come {
    from {
      transform: translateX(46px);
      opacity: 0.2;
    }
  }
  .osd {
    position: fixed;
    z-index: 25;
    top: 50%;
    transform: translate(-50%, -50%);
    display: flex;
    align-items: center;
    gap: 9px;
    /* wide enough for every size, so that it does not grow and shrink with the digits */
    min-width: 98px;
    height: 44px;
    padding: 0 18px;
    justify-content: center;
    border-radius: 22px;
    background: rgba(18, 18, 18, 0.8);
    color: #fff;
    font-size: 16px;
    font-weight: 650;
    white-space: nowrap;
    pointer-events: none;
  }
  .wait {
    position: fixed;
    top: 50%;
    transform: translate(-50%, -50%);
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 11px 16px;
    border-radius: 20px;
    background: rgba(18, 18, 18, 0.72);
    color: #fff;
    font-weight: 600;
    pointer-events: none;
    animation: appear 0.2s;
  }
  .wait i {
    width: 18px;
    height: 18px;
    border-radius: 50%;
    border: 2.5px solid var(--accent);
    border-right-color: transparent;
    animation: turn 0.75s linear infinite;
  }
  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
  .disc {
    position: fixed;
    top: 46%;
    width: 176px;
    height: 176px;
    margin: -88px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    color: var(--accent);
    background: radial-gradient(circle, #1b1b1b 24%, #2c2c2c 25% 26%, #191919 27% 60%, #262626 61% 62%, #161616 63%);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.5);
    pointer-events: none;
    animation: turn 7s linear infinite;
  }
  /* music may play for hours: once nobody is at the window it turns in steps (calm.ts) */
  :global(:root[data-calm]) .disc {
    animation-timing-function: steps(70);
  }
  .disc.still {
    animation-play-state: paused;
  }
  .broken {
    position: fixed;
    top: 46%;
    transform: translate(-50%, -50%);
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 9px;
    max-width: 420px;
    padding: 24px 28px;
    text-align: center;
    border-radius: 20px;
    background: var(--pop);
    box-shadow: var(--pop-shadow);
    overflow-wrap: anywhere;
    animation: rise 0.25s;
  }
  .broken :global(> svg) {
    color: var(--warn-text);
  }
  .broken p {
    color: var(--muted);
  }
  .broken div {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 9px;
    margin-top: 6px;
  }
  .ring {
    position: fixed;
    right: 24px;
    bottom: 24px;
    width: 26px;
    height: 26px;
    z-index: 11;
    transform: rotate(-90deg);
    fill: none;
    stroke: rgba(255, 255, 255, 0.22);
    stroke-width: 2.4;
    pointer-events: none;
    filter: drop-shadow(0 0 3px rgba(0, 0, 0, 0.7));
  }
  .ring .go {
    stroke: rgba(255, 255, 255, 0.9);
    stroke-linecap: round;
    stroke-dasharray: 1;
    animation: ring linear forwards;
  }
  @keyframes ring {
    from {
      stroke-dashoffset: 1;
    }
    to {
      stroke-dashoffset: 0;
    }
  }
  .drop {
    position: fixed;
    inset: var(--win-margin);
    border-radius: var(--win-radius);
    z-index: 60;
    display: grid;
    place-items: center;
    background: rgba(0, 0, 0, 0.5);
    color: #fff;
    pointer-events: none;
    animation: appear 0.12s;
  }
  .drop::before {
    content: "";
    position: absolute;
    inset: 16px;
    border-radius: 16px;
    border: 2.5px dashed color-mix(in srgb, var(--accent) 85%, #fff);
  }
  .drop span {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    font-size: 17px;
    animation: rise 0.2s cubic-bezier(0.3, 1.5, 0.5, 1);
  }
  .edge {
    position: fixed;
    z-index: 90;
  }
  .n,
  .s {
    left: 18px;
    right: 18px;
    height: 12px;
    cursor: ns-resize;
  }
  .w,
  .e {
    top: 18px;
    bottom: 18px;
    width: 12px;
    cursor: ew-resize;
  }
  .n {
    top: 0;
  }
  .s {
    bottom: 0;
  }
  .w {
    left: 0;
  }
  .e {
    right: 0;
  }
  .nw,
  .ne,
  .sw,
  .se {
    width: 18px;
    height: 18px;
  }
  .nw {
    left: 0;
    top: 0;
    cursor: nwse-resize;
  }
  .se {
    right: 0;
    bottom: 0;
    cursor: nwse-resize;
  }
  .ne {
    right: 0;
    top: 0;
    cursor: nesw-resize;
  }
  .sw {
    left: 0;
    bottom: 0;
    cursor: nesw-resize;
  }
  /* Windows' own "show animations" is off */
  :global(.calm *),
  :global(.calm *::before),
  :global(.calm *::after) {
    transition-duration: 0s !important;
  }
  :global(.calm *:not(.spin, .halo, .wait i, .life, .go)) {
    animation-duration: 0s !important;
    animation-delay: 0s !important;
    animation-iteration-count: 1 !important;
  }
</style>
