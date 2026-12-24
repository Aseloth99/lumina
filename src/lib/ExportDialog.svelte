<script lang="ts">
  /** Another format, size or quality. The size shown is not a guess: the file is really made. */
  import { onMount } from "svelte";
  import Dialog from "./Dialog.svelte";
  import Icon from "./Icon.svelte";
  import Select from "./Select.svelte";
  import Slider from "./Slider.svelte";
  import Switch from "./Switch.svelte";
  import type { ExportGuess, ExportOptions, Format } from "./api";
  import { call, errorKey, on } from "./backend";
  import { number, pctText, pixels, size } from "./format";
  import { store } from "./store.svelte";
  import { tr, trf, tx } from "./tr";

  let { paths }: { paths: string[] | null } = $props();
  const many = $derived((paths?.length ?? 1) > 1);
  const FORMATS: { value: Format; label: string }[] = [
    { value: "jpeg", label: "JPEG" },
    { value: "png", label: "PNG" },
    { value: "webp", label: "WebP" },
    { value: "avif", label: "AVIF" },
    { value: "jxl", label: "JPEG XL" },
    { value: "tiff", label: "TIFF" },
    { value: "bmp", label: "BMP" },
  ];
  const s = store.settings;
  let format = $state<Format>(s.export_fmt);
  let mode = $state(s.export_size_mode);
  let edge = $state(s.export_long_edge);
  let percent = $state(s.export_percent);
  let quality = $state(s.export_quality);
  let limitOn = $state(s.export_limit_on);
  let limit = $state(String(s.export_limit_mb).replace(".", s.lang === "en" ? "." : ","));
  let strip = $state(s.export_strip_location);
  let guess = $state.raw<ExportGuess | null>(null);
  let wrong = $state("");
  let trying = $state(false);
  let working = $state<{ done: number; of: number } | null>(null);

  const whole = $derived(format === "png" || format === "tiff" || format === "bmp");
  const mb = $derived(Number(limit.replace(",", ".")));
  const limited = $derived(limitOn && Number.isFinite(mb) && mb > 0);
  const options = $derived<ExportOptions>({
    format,
    size: mode === "original" ? { kind: "original" } : mode === "long_edge" ? { kind: "edge", value: Math.max(16, Math.min(65535, Math.round(edge) || 16)) } : { kind: "percent", value: Math.max(1, Math.min(100, Math.round(percent) || 100)) },
    quality,
    limit: limited ? Math.round(Math.max(0.05, Math.min(500, mb)) * 1048576) : null,
    strip_location: strip,
  });
  let timer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    const o = options;
    if (many) return;
    trying = true;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const g = await call<ExportGuess | null>("export_try", { options: o });
        if (g) [guess, wrong, trying] = [g, "", false];
      } catch (e) {
        [guess, wrong, trying] = [null, errorKey(e), false];
      }
    }, 220);
  });
  onMount(() => {
    const off = on<{ done: number; of: number }>("export", (e) => (working = e));
    return () => {
      clearTimeout(timer);
      void off.then((f) => f());
      void call("export_end").catch(() => {});
    };
  });
  let busy = $state(false);
  async function go() {
    busy = true;
    const r = await store.export(options, paths);
    busy = false;
    working = null;
    if (r !== "done") return;
    void store.set({ export_fmt: format, export_size_mode: mode, export_long_edge: Math.round(edge) || 2048, export_percent: Math.round(percent) || 100, export_quality: quality, export_limit_on: limitOn, ...(limited ? { export_limit_mb: mb } : {}), export_strip_location: strip });
  }
  const from = $derived(store.now?.size ?? 0);
  const less = $derived(guess && from > 0 ? 1 - guess.bytes / from : 0);
</script>

<Dialog title={many ? trf("exportTitleMany", { n: paths!.length }) : tr("exportTitle")} icon="upload" size="wide" backdropCloses={false} onClose={() => (busy && !many ? undefined : (store.dialog = null))}>
  <div class="grid">
    <span>{tr("xFormat")}</span>
    <Select value={format} choices={FORMATS} label={tr("xFormat")} onchange={(v) => (format = v)} />

    <span>{tr("xSize")}</span>
    <div class="szs">
      <div class="seg" role="radiogroup" aria-label={tr("xSize")}>
        {#each [["original", "xOriginal"], ["long_edge", "xEdge"], ["percent", "xPercent"]] as const as [v, k] (v)}<button class={{ on: mode === v }} role="radio" aria-checked={mode === v} onclick={() => (mode = v)}>{tr(k)}</button>{/each}
      </div>
      {#if mode === "long_edge"}<label class="unit"><input class="field num" type="number" min="16" max="65535" bind:value={edge} />px</label>{/if}
      {#if mode === "percent"}<label class="unit"><input class="field num" type="number" min="1" max="100" bind:value={percent} />%</label>{/if}
    </div>

    <span class={{ dim: whole }}>{tr("xQuality")}</span>
    {#if whole}<span class="muted">{tr("xLossless")}</span>{:else}<Slider value={quality} min={1} max={100} label={tr("xQuality")} onchange={(v) => (quality = v)} oninput={(v) => (quality = v)} />{/if}
  </div>
  <div class="opts">
    <div class="lim">
      <Switch checked={limitOn} label={tr("xLimit")} hint={tr("xLimitHint")} onchange={(v) => (limitOn = v)} />
      {#if limitOn}<label class="unit"><input class={["field num", { bad: !limited }]} inputmode="decimal" bind:value={limit} />MB</label>{/if}
    </div>
    <Switch checked={strip} label={tr("xStrip")} hint={tr("xStripHint")} onchange={(v) => (strip = v)} />
  </div>
  <div class={["well guess", { trying }]} aria-live="polite">
    {#if working && busy}
      <b>{trf("xWorking", { n: working.done + 1, of: working.of })}</b>
      <span class="prog"><i style:width="{((working.done + 0.5) / working.of) * 100}%"></i></span>
    {:else if many}
      <span>{tr("xMany")}</span>
    {:else if wrong}
      <span class="tone-bad">{tx(wrong)}</span>
    {:else if guess}
      <div class="big"><b class="num">{size(guess.bytes, store.lang)}</b><span class="num">{pixels(guess.w, guess.h)}{#if limited && !whole} · {tr("xQuality")} {guess.quality}{/if}</span></div>
      <div class="cmp"><span>{trf("xFrom", { size: size(from, store.lang) })}</span>{#if less > 0.005}<em>{trf("xSmaller", { pct: pctText(number(less * 100, store.lang, 0), store.lang) })}</em>{/if}</div>
      <span class="prog"><i style:width="{Math.min(100, (guess.bytes / Math.max(from, guess.bytes, 1)) * 100)}%"></i></span>
    {:else}
      <span class="muted">…</span>
    {/if}
  </div>
  {#snippet actions()}
    <button class="btn" onclick={() => (store.dialog = null)}>{tr("cancel")}</button>
    <button class="btn primary" disabled={busy || !!wrong || (limitOn && !limited)} onclick={go}><Icon name="save" size={15} />{tr("xSaveTo")}</button>
  {/snippet}
</Dialog>

<style>
  .grid {
    display: grid;
    grid-template-columns: 76px minmax(0, 1fr);
    align-items: center;
    gap: 13px 12px;
  }
  .grid > span:not(.muted) {
    font-weight: 600;
    font-size: 12.5px;
  }
  .dim {
    opacity: 0.5;
  }
  .szs {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .unit {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12.5px;
    color: var(--muted);
  }
  .unit .field {
    width: 76px;
    height: 32px;
    text-align: right;
  }
  .opts {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-top: 4px;
  }
  .lim {
    display: grid;
    gap: 6px;
  }
  .lim .unit {
    justify-self: end;
  }
  .guess {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-height: 74px;
    justify-content: center;
    transition: opacity 0.15s;
  }
  .trying {
    opacity: 0.6;
  }
  .big {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
  }
  .big b {
    font-size: 20px;
  }
  .big span,
  .cmp {
    font-size: 12.5px;
    color: var(--muted);
  }
  .cmp {
    display: flex;
    justify-content: space-between;
  }
  .cmp em {
    font-style: normal;
    font-weight: 650;
    color: var(--ok-text);
  }
  .prog {
    display: block;
    height: 6px;
    border-radius: 3px;
    background: color-mix(in srgb, var(--text) 14%, transparent);
    overflow: hidden;
  }
  .prog i {
    display: block;
    height: 100%;
    border-radius: 3px;
    background: var(--accent);
    transition: width 0.3s cubic-bezier(0.2, 0.8, 0.3, 1);
  }
  input[type="number"]::-webkit-inner-spin-button {
    display: none;
  }
</style>
