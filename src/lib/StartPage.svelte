<script lang="ts">
  /** Nothing is open yet: a place to drop files, and the last ones. */
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import { run } from "./actions";
  import { call } from "./backend";
  import { baseName, shortPath } from "./format";
  import { small, type Small } from "./thumbs";
  import { store } from "./store.svelte";
  import { tr } from "./tr";
  let recent = $state.raw<string[]>([]);
  let pics = $state<Record<string, Small | null>>({});
  onMount(() => {
    const off: (() => void)[] = [];
    void call<string[]>("recent")
      .then((l) => {
        recent = l.slice(0, 6);
        for (const p of recent) off.push(small(p, 0, false, (s) => (pics[p] = s)));
      })
      .catch(() => {});
    return () => off.forEach((f) => f());
  });
</script>

<div class="start" role="presentation">
  <div class="mark living" aria-hidden="true"><i></i><i></i><i></i><Icon name="logo" size={58} /></div>
  <h1>{tr("startTitle")}</h1>
  <p>{tr("startHint")}</p>
  <div class="acts">
    <button class="btn big primary" onclick={() => run("openFile")}><Icon name="image" size={18} />{tr("openFile")}</button>
    <button class="btn big" onclick={() => run("openFolder")}><Icon name="folder" size={18} />{tr("openFolder")}</button>
  </div>
  {#if recent.length}
    <div class="recent">
      <h2>{tr("recentTitle")}</h2>
      <div class="cards">
        {#each recent as p, i (p)}
          <button class="card-btn" style:animation-delay="{i * 45}ms" onclick={() => store.cmd("open", { paths: [p], newWindow: false })} title={p}>
            <span class="pic">{#if pics[p]}<img src={pics[p]!.url} alt="" />{:else}<Icon name={/\.[a-z0-9]{2,5}$/i.test(p) ? "image" : "folder"} size={24} />{/if}</span>
            <b>{baseName(p)}</b>
            <small>{shortPath(p.slice(0, p.lastIndexOf("\\")), 24)}</small>
          </button>
        {/each}
      </div>
    </div>
  {/if}
</div>

<style>
  .start {
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 10px;
    padding: 50px 24px 30px;
    text-align: center;
    overflow: auto;
  }
  .mark {
    position: relative;
    width: 128px;
    height: 128px;
    flex: none;
    display: grid;
    place-items: center;
    margin-bottom: 8px;
    border-radius: 40px;
    color: var(--accent-text);
    background: var(--bg);
    box-shadow: var(--raised);
  }
  :global(:root[data-style="glass"]) .mark {
    background: color-mix(in srgb, var(--accent) 9%, transparent);
  }
  .mark :global(svg) {
    animation: iris 26s linear infinite;
  }
  @keyframes iris {
    to {
      transform: rotate(360deg);
    }
  }
  .mark i {
    position: absolute;
    inset: 0;
    border-radius: inherit;
    box-shadow: 0 0 0 1.5px color-mix(in srgb, var(--accent) 55%, transparent);
    animation: wave 4.8s ease-out infinite;
    opacity: 0;
  }
  .mark i:nth-child(2) {
    animation-delay: 1.6s;
  }
  .mark i:nth-child(3) {
    animation-delay: 3.2s;
  }
  @keyframes wave {
    0% {
      opacity: 0.55;
    }
    100% {
      opacity: 0;
      transform: scale(1.42);
    }
  }
  h1 {
    font-size: 21px;
    font-weight: 700;
    letter-spacing: -0.01em;
  }
  p {
    color: var(--muted);
    font-size: 13.5px;
  }
  .acts {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 12px;
    margin-top: 10px;
  }
  .recent {
    margin-top: 26px;
    max-width: 100%;
  }
  h2 {
    font-size: 12px;
    font-weight: 700;
    color: var(--muted);
    margin-bottom: 10px;
  }
  .cards {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 12px;
  }
  .card-btn {
    width: 132px;
    padding: 7px 7px 9px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    text-align: left;
    border-radius: 15px;
    box-shadow: var(--raised-sm);
    animation: rise 0.36s cubic-bezier(0.2, 0.9, 0.3, 1) backwards;
    transition: transform 0.18s cubic-bezier(0.3, 1.5, 0.5, 1);
  }
  :global(:root[data-style="glass"]) .card-btn {
    background: var(--g-card);
  }
  .card-btn:hover {
    transform: translateY(-3px);
  }
  .pic {
    height: 84px;
    border-radius: 10px;
    overflow: hidden;
    display: grid;
    place-items: center;
    color: var(--muted);
    box-shadow: var(--inset-sm);
    margin-bottom: 4px;
  }
  .pic img {
    width: 100%;
    height: 84px;
    object-fit: cover;
    animation: appear 0.3s;
  }
  .card-btn b,
  .card-btn small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 0 3px;
    font-size: 12px;
  }
  .card-btn b {
    font-weight: 600;
  }
  .card-btn small {
    font-size: 11px;
    color: var(--muted);
  }
  @media (max-height: 620px) {
    .recent {
      display: none;
    }
  }
</style>
