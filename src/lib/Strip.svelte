<script lang="ts">
  /** The filmstrip: the files around the one that is shown, which stands in the middle and is the biggest. */
  import Thumb from "./Thumb.svelte";
  import { nameOf, pathOf } from "./gallery";
  import { store } from "./store.svelte";
  import { ui } from "./ui.svelte";
  import { settle } from "./stage.svelte";

  const STEP = 50;
  let box = $state<HTMLElement>();
  let width = $state(600);
  /** Pushed aside with the wheel; goes back to the file that is shown when that changes. */
  let shift = $state(0);
  const at = $derived(store.state?.index ?? 0);
  const n = $derived(store.list.rows.length);
  const middle = $derived(at * STEP + STEP / 2 + shift);
  const half = $derived(Math.ceil(width / STEP / 2) + 3);
  const from = $derived(Math.max(0, Math.floor(middle / STEP) - half));
  const to = $derived(Math.min(n, Math.ceil(middle / STEP) + half));
  $effect(() => {
    void at;
    shift = 0;
  });
  function wheel(e: WheelEvent) {
    e.preventDefault();
    e.stopPropagation();
    const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    shift = Math.min((n - 1 - at) * STEP, Math.max(-at * STEP, shift + Math.sign(d) * Math.min(Math.abs(d), 120) * 1.4));
  }
  $effect(() => {
    void ui.w;
    settle(200);
  });
</script>

<div class="strip" bind:this={box} bind:clientWidth={width} onwheel={wheel} role="listbox" tabindex="-1" aria-label={store.text("strip")}>
  <div class="roll" style:transform="translateX({width / 2 - middle}px)">
    {#each store.list.rows.slice(from, to) as r, k (r[0])}
      {const i = $derived(from + k)}
      <button class={["cell", { now: i === at }]} role="option" aria-selected={i === at} tabindex="-1" style:left="{i * STEP}px" aria-label={nameOf(r)} onclick={() => i !== at && store.goIndex(i)}>
        <span class="pic"><Thumb row={r} path={pathOf(r, store.list.folder)} badges={false} />{#if r[1] === "film"}<i class="film"></i>{/if}</span>
      </button>
    {/each}
  </div>
</div>

<style>
  .strip {
    position: relative;
    width: 100%;
    height: 58px;
    overflow: hidden;
    outline: none;
    mask-image: linear-gradient(90deg, transparent, #000 48px calc(100% - 48px), transparent);
  }
  .roll {
    position: absolute;
    left: 0;
    top: 0;
    height: 100%;
    transition: transform 0.26s cubic-bezier(0.2, 0.8, 0.3, 1);
  }
  .cell {
    position: absolute;
    top: 0;
    width: 50px;
    height: 58px;
    padding: 0;
    display: grid;
    place-items: center;
    background: transparent;
    outline: none;
  }
  .pic {
    position: relative;
    width: 44px;
    height: 44px;
    border-radius: 9px;
    overflow: hidden;
    background: color-mix(in srgb, var(--text) 12%, transparent);
    opacity: 0.72;
    transition:
      transform 0.24s cubic-bezier(0.3, 1.5, 0.5, 1),
      opacity 0.2s,
      box-shadow 0.2s;
  }
  .cell:hover .pic {
    opacity: 1;
    transform: scale(1.07);
  }
  .now .pic,
  .cell.now:hover .pic {
    opacity: 1;
    transform: scale(1.17);
    box-shadow: 0 0 0 2px var(--accent);
  }
  .film {
    position: absolute;
    left: 4px;
    bottom: 4px;
    border: 4px solid transparent;
    border-left: 7px solid #fff;
    border-right: 0;
    filter: drop-shadow(0 0 2px rgba(0, 0, 0, 0.8));
  }
</style>
