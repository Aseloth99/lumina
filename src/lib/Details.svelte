<script lang="ts">
  /** What is known about the file: the panel at the right. Every value can be copied with a click. */
  import Icon from "./Icon.svelte";
  import { bitrate, clock, dateLong, exposure, number, pixels, place, seconds, signed, size, taken } from "./format";
  import type { Key } from "./i18n";
  import { store } from "./store.svelte";
  import { tr, trf } from "./tr";

  const i = $derived(store.info?.path === store.now?.path ? store.info : null);
  const p = $derived(i?.photo ?? null);
  const v = $derived(i?.player ?? null);
  const L = $derived(store.lang);
  const h = $derived(i?.histogram ?? null);

  interface Line {
    key: Key;
    value: string;
    small?: string;
    act?: () => void;
    label?: Key;
  }
  const line = (key: Key, value: string | null | undefined | false, small = "", more: Partial<Line> = {}): Line[] => (value ? [{ key, value, small, ...more }] : []);

  const megapixels = (w: number, h: number) => `${number((w * h) / 1e6, L, 1)} MP`;
  const file = $derived.by((): Line[] => {
    if (!i) return [];
    const n = store.now;
    const dim = n?.full ?? v?.size ?? (i.film?.w && i.film.h ? ([i.film.w, i.film.h] as [number, number]) : null);
    return [
      ...line("dType", (n?.format ?? i.ext).toUpperCase(), n && n.pages > 1 ? `${n.pages}` : ""),
      ...line("dPixels", dim && !n?.vector && pixels(dim[0], dim[1]), dim ? megapixels(dim[0], dim[1]) : ""),
      ...line("dSize", size(i.size, L)),
      ...line("dTaken", p?.taken && taken(p.taken, L)),
      ...line("dModified", dateLong(i.modified, L)),
      ...line("dCreated", i.created && !p?.taken ? dateLong(i.created, L) : null),
      ...line("dFolder", i.folder, "", { act: () => store.outside("explorer", i.path), label: "showInExplorer" }),
      ...line("dBeside", i.beside && i.beside.split("\\").pop()),
    ];
  });
  const camera = $derived.by((): Line[] => {
    if (!p) return [];
    const how = [p.exposure && exposure(p.exposure, L), p.aperture && `f/${number(p.aperture, L, 1)}`, p.iso && `ISO ${p.iso}`].filter(Boolean).join("  ·  ");
    const focal = [p.focal && `${number(p.focal, L, 1)} mm`, p.focal35 && Math.abs(p.focal35 - (p.focal ?? 0)) > 0.5 && `(${p.focal35} mm)`, p.bias ? `${signed(p.bias, L, 1)} EV` : ""].filter(Boolean).join("  ·  ");
    return [
      ...line("dCamera", p.camera),
      ...line("dLens", p.lens),
      ...line("dSettings", how || focal, how ? focal : ""),
      ...line("dFlash", p.flash === null || p.flash === undefined ? null : tr(p.flash ? "flashOn" : "flashOff")),
      ...line("dColours", p.colours),
      ...line("dSoftware", p.software),
      ...line("dArtist", p.artist),
      ...line("dCopyright", p.copyright),
      ...line("dText", p.text),
    ];
  });
  const film = $derived.by((): Line[] => {
    const m = i?.film;
    if (!v && !m) return [];
    const [len, fps, rate] = [v?.length ?? m?.length, v?.fps ?? m?.fps, v?.videoRate ?? m?.video_rate];
    return [
      ...line("dLength", len ? clock(len) : null, len && len < 60 ? seconds(len, L) : ""),
      ...line("dVideo", v?.videoFormat?.toUpperCase() ?? null, [rate && bitrate(rate, L), v?.depth].filter(Boolean).join("  ·  ")),
      ...line("dFrames", fps ? `${number(fps, L)} fps` : null),
      ...line("dHdr", v?.gamma && ["pq", "hlg"].includes(v.gamma) ? (v.gamma === "pq" ? "HDR10 (PQ)" : "HLG") : null, v?.primaries ?? ""),
      ...line("dAudio", v?.audioFormat?.toUpperCase() ?? null, [(v?.channels ?? m?.channels) && trf("channelsN", { n: v?.channels ?? m?.channels ?? 0 }), v?.sampleRate && `${number(v.sampleRate / 1000, L, 1)} kHz`, v?.audioRate && bitrate(v.audioRate, L)].filter(Boolean).join("  ·  ")),
      ...line("dDecoder", v && (v.hw && v.hw !== "no" ? trf("byHardware", { name: v.hw }) : tr("bySoftware"))),
    ];
  });

  /** The columns as one line; the highest single peaks (pure black, pure white) must not flatten the rest. */
  function curve(c: number[]): string {
    const top = Math.max(1, ...c.slice(2, -2));
    const n = c.length - 1;
    return `M0 60${c.map((x, k) => `L${((k / n) * 256).toFixed(1)} ${(60 - Math.min(1, Math.sqrt(x / top)) * 56).toFixed(1)}`).join("")}L256 60Z`;
  }
  const copy = (text: string) => void store.copy("text", null, text);
</script>

{#snippet lines(all: Line[])}
  <dl>
    {#each all as l (l.key)}
      <dt>{tr(l.key)}</dt>
      <dd>
        <button class="val" onclick={() => copy(l.value)}>{l.value}</button>
        {#if l.small}<small>{l.small}</small>{/if}
        {#if l.act && l.label}<button class="lnk" onclick={l.act}>{tr(l.label)}</button>{/if}
      </dd>
    {/each}
  </dl>
{/snippet}

<div class="details">
  <header>
    <h2>{tr("details")}</h2>
    <button class="tool" aria-label={tr("close")} onclick={() => (store.details = false)}><Icon name="x" size={16} /></button>
  </header>
  <div class="body">
    {#if i}
      <button class="fname" onclick={() => copy(i.name)}>{i.name}</button>
      {#if h}
        <svg class="histo" viewBox="0 0 256 60" preserveAspectRatio="none" role="img" aria-label={tr("histogram")}>
          <path class="y" d={curve(h.y)} />
          <path class="r" d={curve(h.r)} />
          <path class="g" d={curve(h.g)} />
          <path class="b" d={curve(h.b)} />
        </svg>
      {/if}
      {@render lines(file)}
      {#if film.length}<h3><Icon name="video" size={14} />{tr("dVideo")}</h3>{@render lines(film)}{/if}
      {#if camera.length}<h3><Icon name="camera" size={14} />{tr("dCamera")}</h3>{@render lines(camera)}{/if}
      {#if p?.gps}
        <h3><Icon name="pin" size={14} />{tr("dPlace")}</h3>
        <dl>
          <dt>{tr("dPlace")}</dt>
          <dd>
            <button class="val" onclick={() => copy(`${p!.gps![0].toFixed(6)}, ${p!.gps![1].toFixed(6)}`)}>{place(p.gps[0], p.gps[1], L)}</button>
            <button class="lnk" onclick={() => store.cmd("link", { url: `https://www.google.com/maps?q=${p!.gps![0].toFixed(6)},${p!.gps![1].toFixed(6)}` })}>{tr("openMap")}</button>
          </dd>
          {#if p.altitude !== null}<dt>{tr("dAltitude")}</dt><dd>{number(p.altitude, L, 0)} m</dd>{/if}
        </dl>
      {/if}
    {:else}
      <div class="wait"><i></i><i></i><i></i><i></i><i></i></div>
    {/if}
  </div>
</div>

<style>
  .details {
    height: 100%;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  header {
    display: flex;
    align-items: center;
    padding: 9px 9px 5px 18px;
  }
  h2 {
    flex: 1;
    font-size: 14px;
    font-weight: 700;
  }
  .body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 2px 8px 16px 18px;
    scrollbar-gutter: stable;
  }
  .fname {
    display: block;
    width: 100%;
    text-align: left;
    background: transparent;
    font-size: 13px;
    font-weight: 600;
    overflow-wrap: anywhere;
    margin-bottom: 10px;
    border-radius: 6px;
  }
  .histo {
    display: block;
    width: 100%;
    height: 66px;
    padding: 5px 0 0;
    margin-bottom: 12px;
    border-radius: 11px;
    background: color-mix(in srgb, #000 34%, transparent);
  }
  :global(:root:not([data-theme="dark"])) .histo {
    background: #2b2b2b;
  }
  .histo path {
    mix-blend-mode: screen;
    opacity: 0.8;
    transition: d 0.35s ease-out;
  }
  .y {
    fill: #6b6b6b;
  }
  .r {
    fill: #d8443e;
  }
  .g {
    fill: #36a852;
  }
  .b {
    fill: #3f77e8;
  }
  h3 {
    display: flex;
    align-items: center;
    gap: 7px;
    margin: 16px 0 8px;
    padding-top: 13px;
    border-top: 1px solid color-mix(in srgb, var(--text) 11%, transparent);
    font-size: 12px;
    font-weight: 700;
  }
  h3 :global(svg) {
    color: var(--accent-text);
  }
  :global(:root[data-style="glass"]) h3 :global(svg) {
    color: color-mix(in srgb, var(--accent) 70%, var(--text));
  }
  dl {
    display: grid;
    grid-template-columns: 88px minmax(0, 1fr);
    gap: 7px 10px;
    font-size: 12.5px;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  dd small {
    display: block;
    color: var(--muted);
    font-size: 11.5px;
    margin-top: 1px;
  }
  .val,
  .lnk {
    background: transparent;
    padding: 0;
    text-align: left;
    overflow-wrap: anywhere;
    border-radius: 5px;
    user-select: text;
    -webkit-user-select: text;
  }
  .val:hover {
    text-decoration: underline dotted;
    text-underline-offset: 3px;
  }
  .lnk {
    display: block;
    margin-top: 2px;
    font-size: 12px;
    font-weight: 600;
    color: var(--accent-text);
  }
  :global(:root[data-style="glass"]) .lnk {
    color: var(--text);
    text-decoration: underline;
    text-decoration-color: var(--accent);
    text-underline-offset: 3px;
  }
  .lnk:hover {
    text-decoration: underline;
  }
  .wait {
    display: grid;
    gap: 12px;
    padding-top: 6px;
  }
  .wait i {
    height: 13px;
    border-radius: 6px;
    background: color-mix(in srgb, var(--text) 12%, transparent);
    animation: breathe 1.1s ease-in-out infinite alternate;
  }
  .wait i:nth-child(2n) {
    width: 70%;
  }
  @keyframes breathe {
    to {
      opacity: 0.4;
    }
  }
</style>
