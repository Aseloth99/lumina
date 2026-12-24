<script lang="ts">
  /** The message at the lower edge; springs up, waits while the pointer is on it. */
  import Icon from "./Icon.svelte";
  import { store } from "./store.svelte";
  let { bottom, middle }: { bottom: number; middle: number } = $props();
  const ICON = { info: "info", success: "check", warn: "warning", error: "warning" };
</script>

{#if store.toast}
  {const m = $derived(store.toast)}
  {#key m.seq}
    <div class={["toast", m.kind]} style:bottom="{bottom}px" style:left="{middle}px" role={m.kind === "error" ? "alert" : "status"} onmouseenter={() => store.holdToast(true)} onmouseleave={() => store.holdToast(false)}>
      <span class="ico"><Icon name={ICON[m.kind]} size={16} /></span>
      <span class="text">{m.text}</span>
      {#if m.act}<button class="act" onclick={() => (store.hideToast(), m.act?.())}>{m.label}</button>{/if}
      <i class="life" style:animation-duration="{m.ms}ms"></i>
    </div>
  {/key}
{/if}

<style>
  .toast {
    position: fixed;
    z-index: 46;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    gap: 10px;
    max-width: min(520px, calc(100vw - 60px));
    min-height: 42px;
    padding: 7px 14px;
    border-radius: 14px;
    overflow: hidden;
    background: var(--pop);
    box-shadow: var(--pop-shadow);
    font-size: 13px;
    font-weight: 550;
    animation: spring 0.42s cubic-bezier(0.2, 1.35, 0.4, 1);
  }
  @keyframes spring {
    from {
      opacity: 0;
      transform: translate(-50%, 26px) scale(0.94);
    }
  }
  .ico {
    display: grid;
    flex: none;
    color: var(--accent-text);
  }
  .success .ico {
    color: var(--ok-text);
  }
  .warn .ico {
    color: var(--warn-text);
  }
  .error .ico {
    color: var(--bad-text);
  }
  .text {
    overflow-wrap: anywhere;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .act {
    flex: none;
    height: 28px;
    padding: 0 12px;
    border-radius: 9px;
    font-weight: 650;
    font-size: 12.5px;
    color: var(--accent-text);
    background: color-mix(in srgb, var(--accent) 15%, transparent);
  }
  .act:hover {
    background: color-mix(in srgb, var(--accent) 27%, transparent);
  }
  .life {
    position: absolute;
    left: 0;
    bottom: 0;
    width: 100%;
    height: 2px;
    background: color-mix(in srgb, var(--accent) 70%, transparent);
    transform-origin: 0 0;
    animation: life linear forwards;
  }
  .toast:hover .life {
    animation: none;
    opacity: 0;
  }
  @keyframes life {
    to {
      transform: scaleX(0);
    }
  }
</style>
