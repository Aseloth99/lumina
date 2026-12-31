<script lang="ts">
  /** A value of the edit panel. It fills from the middle, sticks at 0, and a double click puts it back to 0. */
  let { label, value, min = -100, max = 100, step = 1, text, disabled = false, oninput, onstart }: {
    label: string;
    value: number;
    min?: number;
    max?: number;
    step?: number;
    text: (v: number) => string;
    disabled?: boolean;
    /** While it moves. */
    oninput: (v: number) => void;
    /** Before the first change of a movement. */
    onstart: () => void;
  } = $props();
  let track = $state<HTMLElement>();
  let moving = $state(false);
  const share = $derived((value - min) / (max - min));
  const zero = $derived((0 - min) / (max - min));
  function put(v: number) {
    const r = Math.round(v / step) * step;
    const next = Number(Math.min(max, Math.max(min, r)).toFixed(3));
    if (next !== value) oninput(next);
  }
  function to(e: PointerEvent) {
    const r = track!.getBoundingClientRect();
    const x = e.clientX - r.left;
    put(Math.abs(x - zero * r.width) < 4 ? 0 : min + (x / r.width) * (max - min));
  }
  function down(e: PointerEvent) {
    if (disabled || e.button) return;
    track!.setPointerCapture(e.pointerId);
    onstart();
    moving = true;
    to(e);
  }
  function key(e: KeyboardEvent) {
    const by: Record<string, number> = { ArrowLeft: -step, ArrowDown: -step, ArrowRight: step, ArrowUp: step, PageDown: -step * 10, PageUp: step * 10 };
    const v = e.key === "Home" ? min : e.key === "End" ? max : by[e.key] !== undefined ? value + by[e.key] : null;
    if (v === null || disabled) return;
    e.preventDefault();
    e.stopPropagation();
    if (!e.repeat) onstart();
    put(v);
  }
  function zeroIt() {
    if (disabled || value === 0) return;
    onstart();
    put(0);
  }
</script>

<div class={["es", { disabled, set: value !== 0, moving }]} role="presentation" ondblclick={zeroIt}>
  <span class="l">{label}</span>
  <b class="num">{text(value)}</b>
  <div class="t" bind:this={track} role="slider" tabindex={disabled ? -1 : 0} aria-label={label} aria-valuemin={min} aria-valuemax={max} aria-valuenow={value} aria-valuetext={text(value)} onpointerdown={down} onpointermove={(e) => moving && to(e)} onpointerup={() => (moving = false)} onpointercancel={() => (moving = false)} onlostpointercapture={() => (moving = false)} onkeydown={key}>
    <span class="g"></span><span class="f"><i style:left="{Math.min(share, zero) * 100}%" style:width="{Math.abs(share - zero) * 100}%"></i>{#if zero > 0.01}<em style:left="{zero * 100}%"></em>{/if}</span>
    <span class="k" style:left="{share * 100}%"></span>
  </div>
</div>

<style>
  .es {
    display: grid;
    grid-template-columns: 1fr auto;
    align-items: center;
    row-gap: 1px;
  }
  .disabled {
    opacity: 0.45;
  }
  .l {
    font-size: 12.5px;
  }
  b {
    font-size: 12px;
    font-weight: 550;
    color: var(--muted);
  }
  .set b {
    color: var(--accent-text);
    font-weight: 700;
  }
  :global(:root[data-style="glass"]) .set b {
    color: var(--text);
  }
  .t {
    grid-column: 1 / -1;
    position: relative;
    height: 20px;
    margin: 0 7px;
    cursor: pointer;
    touch-action: none;
    outline: none;
  }
  .g {
    position: absolute;
    left: -7px;
    right: -7px;
    top: 8px;
    height: 4px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--text) 18%, transparent);
  }
  .f {
    position: absolute;
    inset: 8px 0 auto;
    height: 4px;
  }
  .f i {
    position: absolute;
    height: 4px;
    background: var(--accent);
    border-radius: 2px;
  }
  .f em {
    position: absolute;
    top: -2px;
    width: 2px;
    height: 8px;
    margin-left: -1px;
    border-radius: 1px;
    background: color-mix(in srgb, var(--text) 40%, transparent);
  }
  .k {
    position: absolute;
    top: 3px;
    width: 14px;
    height: 14px;
    margin-left: -7px;
    border-radius: 50%;
    background: #fff;
    box-shadow:
      0 1px 4px rgba(0, 0, 0, 0.45),
      0 0 0 1px rgba(0, 0, 0, 0.12);
    transition: transform 0.15s cubic-bezier(0.3, 1.6, 0.5, 1);
  }
  .set .k {
    box-shadow:
      0 1px 4px rgba(0, 0, 0, 0.45),
      inset 0 0 0 3.5px var(--accent);
  }
  .t:hover .k,
  .moving .k {
    transform: scale(1.18);
  }
  .t:focus-visible .k {
    outline: 2px solid var(--accent-text);
    outline-offset: 2px;
  }
</style>
