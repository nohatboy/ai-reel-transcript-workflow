import type { CSSProperties } from "react";

// Normalized element placement, shared by the compositions and the dashboard
// preview/editor.
//
// A Position is the element CENTER in normalized [0, 1] canvas coordinates —
// resolution independent, so the same values drive the 576x1004 render, the
// dashboard HTML preview, and (later) the 1080x1920 upload covers.

export type Position = {
  /** 0 = left edge, 1 = right edge */
  x: number;
  /** 0 = top edge, 1 = bottom edge */
  y: number;
};

export const DEFAULT_POSITION: Position = { x: 0.5, y: 0.5 };

/** Clamp into [0, 1] — the dashboard drag picker can overshoot by a few px. */
export const clamp01 = (n: number): number => Math.min(1, Math.max(0, n));

/**
 * Style for an overlay smaller than the canvas: a plain absolutely-positioned
 * <div> centered at the given normalized point (per the Remotion AbsoluteFill
 * guide — do NOT try to position <AbsoluteFill> itself with left/top).
 */
export function positioned(
  pos: Position,
  width: number,
  height: number,
): CSSProperties {
  return {
    position: "absolute",
    left: Math.round(clamp01(pos.x) * width),
    top: Math.round(clamp01(pos.y) * height),
    // center the element on the point so the dashboard preview and the render
    // place it identically regardless of the element's own size
    transform: "translate(-50%, -50%)",
  };
}
