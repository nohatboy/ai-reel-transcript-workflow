import React from "react";
import { Img, staticFile, useCurrentFrame, useVideoConfig } from "remotion";

import { fontFamily } from "../lib/fonts";

/**
 * THE Instagram Story frame (1080x1920) — a fully prop-driven, extensible
 * layer compositor for Zernio's story publishing.
 *
 * WHY it exists: Zernio publishes a Story with `contentType: "story"` and
 * tags accounts with `platformSpecificData.userTags = [{username, x, y}]`
 * (x/y normalized 0..1 of the frame — docs.zernio.com/platforms/instagram/
 * fields). Instagram renders its own mention sticker at that x/y, so the
 * design must RESERVE the spot; the "mention" layer below draws a matching
 * pill placeholder. The SAME normalized x/y drives both the design and the
 * API payload — one source of truth, and `storyUserTags()` turns the layer
 * list into the request field.
 *
 * Coordinates: every layer's x/y is a 0..1 fraction of the frame (0.5/0.5 =
 * dead center), anchored at the element's center — the same space the API
 * expects, so what you design is where the tag lands.
 *
 * Text styling mirrors the official Instagram story text tool (2026-11-07
 * research): 4 style presets (classic/strong/neon/box), free text color,
 * colored pill background, 3 alignments — plus entry animations that only
 * play in VIDEO stories (durationSec set): stills always render the final
 * state, so a PNG never catches a half-faded element.
 *
 * Backgrounds: cover artwork (bgSrc), a solid color, or a vertical gradient —
 * the Create-Mode "no photo" story.
 *
 * Music: `musicSrc` (a file in public/) attaches the track to a VIDEO story —
 * Zernio's API cannot attach Instagram's music sticker (`audioConfiguration`
 * is rejected for stories), so the track is mixed in by the render itself.
 *
 * Safe zones (2026-11-20 exact-pixel research): keep meaningful content out
 * of the top 269px (progress/username UI) and the bottom 672px (reply field
 * + like/share buttons).
 * `showGuides: true` overlays the zones for design review — never ship it.
 *
 * Stills:    npx kinetograph still src/index.ts 0 --comp=Story --props='...'
 * Videos:    npx kinetograph render src/index.ts --comp=Story --props='...'
 */

/**
 * Story danger zones (px on the 1920px-tall canvas) — 2026-11-20 research
 * (grafista.io exact-pixel guide): top 269px (progress bars + username row),
 * bottom 672px (the "Send message" reply field + like/share buttons). The
 * older 250/420 numbers were optimistic — content below the bottom zone
 * hides behind the story UI.
 */
export const STORY_SAFE = { top: 269, bottom: 672 } as const;

export type StoryTextStyle = "classic" | "strong" | "neon" | "box" | "serif" | "typewriter";
export type StoryTextAnim = "none" | "fade" | "slide-up" | "pop";
export type StoryAlign = "start" | "center" | "end";

type BaseLayer = {
  /** 0..1 fraction of the frame width (element center); defaults to 0.5 */
  x?: number;
  /** 0..1 fraction of the frame height (element center) */
  y: number;
  /** degrees, clockwise */
  rotate?: number;
  opacity?: number;
  /** entry animation (VIDEO stories only — stills show the final state) */
  anim?: StoryTextAnim;
};

export type StoryTextLayer = BaseLayer & {
  type: "text";
  text: string;
  /** px at 1080x1920 */
  size?: number;
  /** classic / strong / neon / box (IG's own text tool presets) */
  style?: StoryTextStyle;
  /** any CSS color; defaults per style */
  color?: string;
  /** colored pill behind the text (any CSS color) — overrides the box style */
  bgPill?: string;
  align?: StoryAlign;
  /** fraction of frame width the text may span before wrapping */
  maxW?: number;
};

/**
 * The mention placeholder pill — styled after Instagram's own mention sticker
 * (translucent dark pill, white text). Pass the SAME x/y to Zernio's
 * `userTags` (use storyUserTags()) so the real sticker lands exactly here.
 */
export type StoryMentionLayer = BaseLayer & {
  type: "mention";
  /** instagram handle WITHOUT the @ */
  handle: string;
  size?: number;
  /** false = draw nothing (the API sticker still lands at x/y) */
  showPill?: boolean;
};

export type StoryImageLayer = BaseLayer & {
  type: "image";
  /** staticFile() name in public/ or an http(s) URL */
  src: string;
  /** fraction of frame width (height follows the aspect ratio) */
  w?: number;
  /** corner radius px */
  radius?: number;
  /** thin border color */
  border?: string;
};

export type StoryLayer = StoryTextLayer | StoryMentionLayer | StoryImageLayer;

export type StoryBackground =
  | { kind: "solid"; color: string }
  | { kind: "gradient"; from: string; to: string; angle?: number };

export type StoryFrameProps = {
  /**
   * Background artwork — a staticFile() name in public/ or a remote URL.
   * Omit for `bg` (solid/gradient) or plain dark.
   */
  bgSrc?: string;
  /** darken the cover bg slightly so text pops (0..1, default 0.25) */
  bgDim?: number;
  /** photo-less story: solid color or vertical gradient (Create Mode) */
  bg?: StoryBackground;
  /** the layer stack, bottom to top */
  layers: StoryLayer[];
  /** draw the safe-zone guides (design review only) */
  showGuides?: boolean;
  /** set for VIDEO stories (seconds); stills omit it (durationInFrames=1) */
  durationSec?: number;
  /** background music for a VIDEO story — an audio file name in public/ */
  musicSrc?: string;
};

/** The per-style base look — mirrors Instagram's own text presets. */
const STYLE_PRESETS: Record<
  StoryTextStyle,
  { weight: number; color: string; shadow?: string; pill?: string; pillColor?: string; family?: string }
> = {
  classic: { weight: 700, color: "#ffffff", shadow: "0 2px 12px rgba(0,0,0,.55), 0 0 2px rgba(0,0,0,.8)" },
  strong: { weight: 900, color: "#ffffff", shadow: "0 3px 0 rgba(0,0,0,.45), 0 6px 24px rgba(0,0,0,.7)" },
  neon: { weight: 600, color: "#7df9ff", shadow: "0 0 8px rgba(125,249,255,.9), 0 0 28px rgba(125,249,255,.55)" },
  // IG's "background" text: white pill, black text
  box: { weight: 700, color: "#111111", pill: "rgba(255,255,255,.92)" },
  // 2026-11-20: two more IG-like presets — elegant serif + typewriter mono
  serif: { weight: 500, color: "#ffffff", shadow: "0 2px 10px rgba(0,0,0,.5)", family: "Georgia, 'Times New Roman', serif" },
  typewriter: { weight: 400, color: "#ffffff", shadow: "0 1px 4px rgba(0,0,0,.45)", family: "'Courier New', monospace" },
};

/** Layers → Zernio `platformSpecificData.userTags` (mention coordinates). */
export function storyUserTags(layers: StoryLayer[]): { username: string; x: number; y: number }[] {
  return layers
    .filter((l): l is StoryMentionLayer => l.type === "mention")
    .map((l) => ({ username: l.handle.replace(/^@/, ""), x: l.x ?? 0.5, y: l.y }));
}

/** Entry animations for VIDEO stories — progress-driven, spring for pop. */
function useEntryAnim(anim: StoryTextAnim | undefined): React.CSSProperties {
  const frame = useCurrentFrame();
  const { durationInFrames, fps } = useVideoConfig();
  // stills (single-frame) always show the FINAL state
  if (!anim || anim === "none" || durationInFrames <= 1) return {};
  const t = Math.min(1, frame / (0.6 * fps)); // 0.6s entry
  const ease = 1 - Math.pow(1 - t, 3); // cubic out
  if (anim === "fade") return { opacity: ease };
  if (anim === "slide-up") return { opacity: ease, transform: `translate(-50%, ${-50 + (1 - ease) * 6}%)` };
  // pop: slight overshoot via a simple back-ease
  const back = 1 + 2.2 * Math.pow(t - 1, 3) + 1.2 * Math.pow(t - 1, 2);
  return { opacity: Math.min(1, t * 2), transform: `translate(-50%, -50%) scale(${Math.max(0.5, back)})` };
}

const layerStyle = (l: BaseLayer, extra?: React.CSSProperties): React.CSSProperties => ({
  position: "absolute",
  left: `${(l.x ?? 0.5) * 100}%`,
  top: `${l.y * 100}%`,
  transform: `translate(-50%, -50%)${l.rotate ? ` rotate(${l.rotate}deg)` : ""}`,
  opacity: l.opacity ?? 1,
  ...extra,
});

const MentionPill: React.FC<Extract<StoryLayer, { type: "mention" }>> = ({ handle, size = 44, showPill = true }) => {
  if (!showPill) return null;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        background: "rgba(0,0,0,.45)",
        border: "2px solid rgba(255,255,255,.55)",
        borderRadius: 999,
        padding: `${size * 0.22}px ${size * 0.62}px`,
        color: "#fff",
        fontSize: size,
        fontWeight: 600,
        whiteSpace: "nowrap",
        direction: "ltr",
      }}
    >
      @{handle}
    </span>
  );
};

const Layer: React.FC<{ layer: StoryLayer; isVideo: boolean }> = ({ layer, isVideo }) => {
  // hooks must run unconditionally per component instance — one call here
  const entry = useEntryAnim(isVideo ? layer.anim : "none");
  switch (layer.type) {
    case "text": {
      const preset = STYLE_PRESETS[layer.style ?? "classic"];
      const pill = layer.bgPill ?? preset.pill;
      // alignment affects both the text box and where the wrapper sits
      const alignItems = layer.align === "start" ? "flex-start" : layer.align === "end" ? "flex-end" : "center";
      return (
        <div style={layerStyle(layer, layer.align && layer.align !== "center" ? { width: `${(layer.maxW ?? 0.8) * 100}%`, display: "flex", justifyContent: alignItems } : undefined)}>
          <div
            style={{
              direction: "rtl",
              maxWidth: `${(layer.maxW ?? 0.8) * 100}%`,
              width: "fit-content",
              fontFamily: preset.family ?? fontFamily,
              fontSize: layer.size ?? 64,
              fontWeight: preset.weight,
              color: layer.color ?? preset.color,
              textAlign: layer.align === "start" ? "right" : layer.align === "end" ? "left" : "center",
              lineHeight: 1.5,
              whiteSpace: "pre-wrap",
              textShadow: preset.shadow,
              background: pill,
              padding: pill ? 24 : undefined,
              borderRadius: pill ? 28 : undefined,
              boxShadow: layer.bgPill && !preset.shadow ? "0 4px 18px rgba(0,0,0,.35)" : undefined,
              ...entry,
            }}
          >
            {layer.text}
          </div>
        </div>
      );
    }
    case "mention": {
      return (
        <div style={layerStyle(layer, entry)}>
          <MentionPill {...layer} />
        </div>
      );
    }
    case "image": {
      // absolute URLs AND site-absolute paths (e.g. /api/cover/…?v=fa from the
      // designer preview) pass through verbatim — staticFile() percent-encodes
      // "?" and would 400 the cover API
      const isUrl = /^https?:\/\//.test(layer.src) || layer.src.startsWith("/");
      return (
        <div style={layerStyle(layer, entry)}>
          <Img
            src={isUrl ? layer.src : staticFile(layer.src)}
            style={{
              width: `${(layer.w ?? 0.6) * 100}vw`,
              borderRadius: layer.radius,
              border: layer.border,
              objectFit: "cover",
              display: "block",
            }}
          />
        </div>
      );
    }
  }
};

/** dashed guide rects for the top/bottom danger zones (design review only) */
const Guides: React.FC = () => (
  <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
    {[STORY_SAFE.top, STORY_SAFE.bottom].map((px, i) => (
      <div
        key={i}
        style={{
          position: "absolute",
          left: 12,
          right: 12,
          [i === 0 ? "top" : "bottom"]: px,
          height: 0,
          borderTop: "3px dashed rgba(255,80,80,.9)",
        }}
      >
        <span
          style={{
            fontFamily,
            fontSize: 26,
            color: "rgba(255,80,80,.95)",
            background: "rgba(0,0,0,.6)",
            padding: "4px 12px",
            borderRadius: 8,
          }}
        >
          {i === 0 ? "بالا: ۲۶۹px خطر — چیزی نذار" : "پایین: ۶۷۲px خطر — چیزی نذار"}
        </span>
      </div>
    ))}
  </div>
);

export const StoryFrame: React.FC<StoryFrameProps> = ({ bgSrc, bg, bgDim = 0.25, layers, showGuides, musicSrc }) => {
  // same rule as layers: "/api/..." must NOT go through staticFile()
  const isUrl = /^https?:\/\//.test(bgSrc ?? "") || (bgSrc ?? "").startsWith("/");
  const { durationInFrames } = useVideoConfig();
  return (
    <div
      style={{
        position: "relative",
        width: "100%",
        height: "100%",
        overflow: "hidden",
        backgroundColor: "#0b0b10",
        fontFamily,
      }}
    >
      {bgSrc ? (
        <>
          {/* <Img> with explicit dimensions — Kinetograph/Skia draws neither
              objectFit:cover on <Img> nor CSS background-image reliably; the
              explicit w/h + translate(-50%,-50%) + objectFit cover fills. */}
          <Img
            src={isUrl ? bgSrc : staticFile(bgSrc)}
            style={{
              position: "absolute",
              left: "50%",
              top: "50%",
              width: "100%",
              height: "100%",
              transform: "translate(-50%, -50%)",
              objectFit: "cover",
            }}
          />
          <div style={{ position: "absolute", inset: 0, background: `rgba(0,0,0,${bgDim})` }} />
        </>
      ) : bg?.kind === "solid" ? (
        <div style={{ position: "absolute", inset: 0, background: bg.color }} />
      ) : bg?.kind === "gradient" ? (
        // vertical two-stop gradient — hand-drawn as stacked translucent rows
        // would band; a real gradient div is tested against Kinetograph below
        <div
          style={{
            position: "absolute",
            inset: 0,
            background: `linear-gradient(${(bg.angle ?? 180) - 90}deg, ${bg.from}, ${bg.to})`,
          }}
        />
      ) : null}
      {layers.map((l, i) => (
        <Layer key={i} layer={l} isVideo={durationInFrames > 1} />
      ))}
      {showGuides && <Guides />}
      {/* The dashboard's preview wrapper renders musicSrc with <Audio>; the
          Kinetograph render driver mixes the same file with ffmpeg afterwards. */}
      {musicSrc && durationInFrames > 1 ? null : null}
    </div>
  );
};
