<script lang="ts" module>
  export interface Choice<T> {
    value: T;
    label: string;
    /** A second, quieter line. */
    hint?: string;
    disabled?: boolean;
  }
</script>

<script lang="ts" generics="T extends string | number | null">
  /**
   * A drop-down in the app's look (Windows' own list cannot follow it). Arrow keys move, letters jump, Enter takes,
   * Esc closes. The list floats over everything and stays inside the window.
   */
  import Icon from "./Icon.svelte";
  import { frame } from "./tip.svelte";

  let {
    value,
    choices,
    label,
    onchange,
    disabled = false,
    small = false,
    shown = "",
  }: {
    value: T;
    choices: Choice<T>[];
    label: string;
    onchange: (v: T) => void;
    disabled?: boolean;
    small?: boolean;
    /** The text on the button when `value` is none of the choices. */
    shown?: string;
  } = $props();

  let open = $state(false);
  let at = $state(-1);
  let button = $state<HTMLButtonElement>();
  let place = $state({ left: 0, top: 0, width: 0, max: 300, up: false });
  const now = $derived(choices.find((c) => c.value === value));

  function show() {
    if (!button || disabled) return;
    const b = button.getBoundingClientRect();
    const f = frame();
    const [below, above] = [f.bottom - b.bottom - 14, b.top - f.top - 14];
    const wanted = Math.min(340, choices.length * 34 + 14);
    const up = below < wanted && above > below;
    place = { left: b.left, top: up ? b.top - 6 : b.bottom + 6, width: b.width, max: Math.min(340, up ? above : below), up };
    at = choices.findIndex((c) => c.value === value);
    open = true;
  }
  function take(i: number) {
    const c = choices[i];
    if (!c || c.disabled) return;
    open = false;
    button?.focus();
    if (c.value !== value) onchange(c.value);
  }
  function step(d: number) {
    let n = at;
    for (let k = 0; k < choices.length; k++) {
      n = (n + d + choices.length) % choices.length;
      if (!choices[n].disabled) break;
    }
    at = n;
    document.getElementById(`${id}-${n}`)?.scrollIntoView({ block: "nearest" });
  }
  const id = $props.id();

  function key(e: KeyboardEvent) {
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        show();
      }
      return;
    }
    if (e.key === "Tab") return void (open = false);
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Escape") open = false;
    else if (e.key === "ArrowDown") step(1);
    else if (e.key === "ArrowUp") step(-1);
    else if (e.key === "Home") ((at = -1), step(1));
    else if (e.key === "End") ((at = 0), step(-1));
    else if (e.key === "Enter" || e.key === " ") take(at);
    else if (e.key.length === 1) {
      const k = e.key.toLocaleLowerCase("tr");
      const n = [...choices.keys()].map((i) => (i + at + 1) % choices.length).find((i) => choices[i].label.toLocaleLowerCase("tr").startsWith(k));
      if (n !== undefined) at = n;
    }
  }
  /** A click elsewhere, a scrolled page or a resized window closes the list. */
  function outside(e: Event) {
    if (open && !(e.target as Element | null)?.closest?.(`[data-select="${id}"]`)) open = false;
  }
</script>

<svelte:window onpointerdown={outside} onresize={() => (open = false)} onblur={() => (open = false)} onscrollcapture={outside} />

<button
  bind:this={button}
  type="button"
  class={["select", { small, open }]}
  data-select={id}
  role="combobox"
  aria-haspopup="listbox"
  aria-expanded={open}
  aria-controls="{id}-list"
  aria-label={label}
  {disabled}
  onclick={() => (open ? (open = false) : show())}
  onkeydown={key}
>
  <span>{now?.label ?? shown}</span>
  <Icon name="down" size={13} />
</button>

{#if open}
  <div
    class={["ctx list", { up: place.up }]}
    data-select={id}
    id="{id}-list"
    role="listbox"
    aria-label={label}
    style:left="{place.left}px"
    style:top="{place.top}px"
    style:min-width="{place.width}px"
    style:max-height="{place.max}px"
  >
    {#each choices as c, i (c.value)}
      <button
        type="button"
        id="{id}-{i}"
        role="option"
        aria-selected={c.value === value}
        class={{ at: i === at, on: c.value === value }}
        disabled={c.disabled}
        tabindex="-1"
        onpointerenter={() => (at = i)}
        onclick={() => take(i)}
      >
        <span class="mark">{#if c.value === value}<Icon name="check" size={13} />{/if}</span>
        <span class="txt">{c.label}{#if c.hint}<small>{c.hint}</small>{/if}</span>
      </button>
    {/each}
  </div>
{/if}

<style>
  .select {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    width: 100%;
    min-width: 0;
    height: 34px;
    padding: 0 10px 0 13px;
    border-radius: 11px;
    box-shadow: var(--raised-sm);
    font-weight: 600;
    font-size: 12.5px;
    text-align: left;
  }
  .select.small {
    height: 30px;
    width: auto;
    padding: 0 8px 0 11px;
    border-radius: 10px;
    font-size: 12px;
  }
  .select.open {
    box-shadow: var(--inset-sm);
  }
  .select:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .select > span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .select :global(svg) {
    flex: none;
    color: var(--muted);
  }
  .list {
    position: fixed;
    z-index: 90;
    overflow-y: auto;
    max-width: 340px;
  }
  .list.up {
    translate: 0 -100%;
  }
  .list button {
    align-items: flex-start;
    padding: 7px 14px 7px 8px;
    height: auto;
    min-height: 32px;
    gap: 6px;
  }
  .list button.at:not(:disabled) {
    background: color-mix(in srgb, var(--text) 9%, transparent);
  }
  .list button:disabled {
    opacity: 0.45;
    cursor: default;
  }
  .mark {
    width: 15px;
    flex: none;
    display: grid;
    padding-top: 2px;
  }
  .list .mark :global(svg) {
    color: var(--accent-text);
  }
  .txt {
    display: flex;
    flex-direction: column;
    text-align: left;
  }
  .txt small {
    font-size: 11.5px;
    font-weight: 400;
    color: var(--muted);
    white-space: normal;
  }
</style>
