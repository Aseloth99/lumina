<script lang="ts">
  /** One small picture; fades in when it is there. */
  import type { Row } from "./api";
  import Icon from "./Icon.svelte";
  import { clock } from "./format";
  import { have, small, type Small } from "./thumbs";
  /** `edge`: how long the picture's longer side is on the page. */
  let { row, path, badges = true, delay = 0, edge = 0, onshape }: { row: Row; path: string; badges?: boolean; delay?: number; edge?: number; onshape?: (ratio: number) => void } = $props();
  // svelte-ignore state_referenced_locally
  let pic = $state.raw<Small | null | undefined>(have(path, row[6]) ?? undefined);
  // what was there from the beginning needs no entrance
  // svelte-ignore state_referenced_locally
  const early = pic !== undefined;
  function loaded(e: Event) {
    const i = e.currentTarget as HTMLImageElement;
    onshape?.(i.naturalWidth / i.naturalHeight);
  }
  const big = $derived(edge * devicePixelRatio > 480);
  $effect(() => small(path, row[6], big, (s) => (pic = s ?? (big ? have(path, row[6]) : null))));
</script>

{#if pic}
  <img src={pic.url} alt="" draggable="false" onload={loaded} class={{ early }} style:animation-delay="{delay}ms" />
{:else if pic === null}
  <span class="none"><Icon name={row[1] === "film" ? "video" : "image"} size={22} /></span>
{/if}
{#if badges}
  {#if row[1] === "film"}
    <span class="tag"><Icon name="play" size={9} />{#if pic?.length}{clock(pic.length / 1000)}{/if}</span>
  {:else if row[4]}
    <span class="tag live"><Icon name="live" size={12} /></span>
  {:else if row[1] === "raw"}
    <span class="tag">RAW</span>
  {/if}
  {#if row[5]}<span class="star"><Icon name="starFull" size={13} /></span>{/if}
{/if}

<style>
  img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    border-radius: inherit;
    animation: into 0.32s ease-out backwards;
  }
  img.early {
    animation: none;
  }
  @keyframes into {
    from {
      opacity: 0;
      transform: scale(0.94);
    }
  }
  .none {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    color: var(--muted);
  }
  .tag {
    position: absolute;
    left: 5px;
    bottom: 5px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    height: 18px;
    padding: 0 6px;
    border-radius: 9px;
    background: rgba(0, 0, 0, 0.62);
    color: #fff;
    font-size: 10.5px;
    font-weight: 650;
    font-variant-numeric: tabular-nums;
  }
  .tag.live {
    padding: 0 4px;
  }
  .star {
    position: absolute;
    right: 5px;
    top: 5px;
    display: grid;
    padding: 3px;
    border-radius: 50%;
    background: rgba(0, 0, 0, 0.5);
    color: #ffd34d;
  }
</style>
