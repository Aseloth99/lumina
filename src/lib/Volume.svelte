<script lang="ts">
  /** The sound button; its slider rises while the pointer is there. The wheel works on it, too. */
  import Icon from "./Icon.svelte";
  import { store } from "./store.svelte";
  import { tip } from "./tip.svelte";
  import { tr } from "./tr";
  import type { Film } from "./api";
  let { film }: { film: Film } = $props();
  let open = $state(false);
  let track = $state<HTMLElement>();
  let moving = $state<number | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const now = $derived(moving ?? (film.muted ? 0 : film.volume));
  function show(on: boolean) {
    clearTimeout(timer);
    if (on) open = film.hasSound;
    else timer = setTimeout(() => moving === null && (open = false), 420);
  }
  function to(e: PointerEvent) {
    const r = track!.getBoundingClientRect();
    moving = Math.round(Math.min(1, Math.max(0, (r.bottom - e.clientY) / r.height)) * 100);
    void store.filmDo("volume", moving);
  }
</script>

<div class="vol" role="presentation" onmouseenter={() => show(true)} onmouseleave={() => show(false)} onwheel={(e) => (e.stopPropagation(), store.volume(e.deltaY < 0 ? 5 : -5))}>
  <button class="tool" disabled={!film.hasSound} aria-label={tr("sound")} onclick={() => store.filmDo("mute")} {@attach tip(() => (film.hasSound ? undefined : tr("noSound")))}>
    <Icon name={film.muted || !film.hasSound || film.volume === 0 ? "mute" : film.volume < 50 ? "soundLow" : "sound"} size={19} />
  </button>
  {#if open}
    <div class="pop">
      <b class="num">{now}</b>
      <div
        class="track"
        role="slider"
        tabindex="-1"
        aria-label={tr("sound")}
        aria-valuemin="0"
        aria-valuemax="100"
        aria-valuenow={now}
        bind:this={track}
        onpointerdown={(e) => (track!.setPointerCapture(e.pointerId), to(e))}
        onpointermove={(e) => moving !== null && to(e)}
        onlostpointercapture={() => setTimeout(() => (moving = null), 120)}
      >
        <i style:height="{now}%"></i>
      </div>
    </div>
  {/if}
</div>

<style>
  .vol {
    position: relative;
    flex: none;
  }
  .pop {
    position: absolute;
    z-index: 30;
    left: 50%;
    bottom: calc(100% + 8px);
    margin-left: -23px;
    width: 46px;
    padding: 9px 0 13px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 7px;
    border-radius: 15px;
    background: rgba(18, 18, 18, 0.93);
    color: #fff;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
    font-size: 12px;
    animation: rise 0.16s cubic-bezier(0.2, 0.9, 0.3, 1);
  }
  /* the way from the button to the slider */
  .pop::after {
    content: "";
    position: absolute;
    inset: 100% 0 -12px;
  }
  .track {
    position: relative;
    width: 24px;
    height: 118px;
    cursor: pointer;
    touch-action: none;
  }
  .track::before,
  .track i {
    content: "";
    position: absolute;
    left: 9px;
    right: 9px;
    bottom: 0;
    height: 100%;
    border-radius: 3px;
    background: rgba(255, 255, 255, 0.24);
  }
  .track i {
    background: var(--accent);
  }
  .track i::after {
    content: "";
    position: absolute;
    left: 50%;
    top: -7px;
    width: 14px;
    height: 14px;
    margin-left: -7px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
  }
</style>
