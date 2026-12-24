<script lang="ts">
  /** A slider with its value beside it; saved when it is let go (`onchange`), shown while it moves (`oninput`). */
  let {
    value,
    min,
    max,
    step = 1,
    label,
    text = String,
    ends = null,
    disabled = false,
    onchange,
    oninput,
  }: {
    value: number;
    min: number;
    max: number;
    step?: number;
    label: string;
    /** The value in words. */
    text?: (v: number) => string;
    /** What the two ends mean. */
    ends?: [string, string] | null;
    disabled?: boolean;
    onchange: (v: number) => void;
    oninput?: (v: number) => void;
  } = $props();
  let moving = $state<number | null>(null);
  const now = $derived(moving ?? value);
</script>

<div class={["slider", { disabled }]}>
  <input
    type="range"
    {min}
    {max}
    {step}
    {disabled}
    value={now}
    aria-label={label}
    aria-valuetext={text(now)}
    style:--p="{((now - min) / (max - min)) * 100}%"
    oninput={(e) => {
      moving = Number(e.currentTarget.value);
      oninput?.(moving);
    }}
    onchange={(e) => {
      const v = Number(e.currentTarget.value);
      moving = null;
      if (v !== value) onchange(v);
    }}
  />
  <b>{text(now)}</b>
</div>
{#if ends}<div class="ends"><span>{ends[0]}</span><span>{ends[1]}</span></div>{/if}

<style>
  .slider {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .slider.disabled {
    opacity: 0.5;
  }
  b {
    min-width: 34px;
    text-align: right;
    font-size: 12.5px;
    font-variant-numeric: tabular-nums;
  }
  input {
    flex: 1;
    min-width: 0;
    height: 22px;
    appearance: none;
    background: transparent;
    cursor: pointer;
    margin: 0;
    border-radius: 11px;
  }
  input::-webkit-slider-runnable-track {
    height: 8px;
    border-radius: 4px;
    background: linear-gradient(90deg, var(--accent) var(--p), transparent var(--p));
    box-shadow: var(--inset-sm);
  }
  input::-webkit-slider-thumb {
    appearance: none;
    width: 18px;
    height: 18px;
    margin-top: -5px;
    border-radius: 50%;
    border: 4px solid var(--thumb);
    background: var(--accent);
    box-shadow:
      0 1px 4px rgba(0, 0, 0, 0.35),
      0 0 0 1px color-mix(in srgb, var(--text) 10%, transparent);
  }
  .slider {
    --thumb: #f7f7f7;
  }
  :global(:root[data-theme="dark"]) .slider {
    --thumb: #dcdcdc;
  }
  .ends {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: var(--muted);
    margin-top: -4px;
    padding-right: 46px;
  }
</style>
