import React from "react";
import { useVideoConfig } from "remotion";

import { fontFamily as defaultFontFamily } from "../lib/fonts";
import { clamp01, positioned, type Position } from "../lib/layout";

export type EpisodeLabelProps = {
  /** «قسمت یکم» — the caller (render driver) supplies the final Persian text */
  text: string;
  /** Element center, normalized canvas coordinates; default: bottom-center */
  position?: Position;
  /** Font family — defaults to the shared Vazirmatn */
  fontFamily?: string;
  /** 400 | 500 | 700 */
  fontWeight?: number;
  /** Text color — default #1A1208 (dark on gold) */
  textColor?: string;
  /** Pill background color — default #F2C14E gold */
  bgColor?: string;
  /** Multiplier on the default size */
  scale?: number;
  /** 0..1 */
  opacity?: number;
};

/** Default label position: bottom-center, clear of Instagram's own overlays. */
export const DEFAULT_LABEL_POSITION: Position = { x: 0.5, y: 0.85 };

/**
 * «قسمت N» label — one of the three building blocks of the Thumbnail
 * composition. Proportions mirror the approved ep01 design (gold box, dark
 * bold text) but every visual value is a prop so the dashboard can restyle it
 * per series without touching code.
 */
export const EpisodeLabel: React.FC<EpisodeLabelProps> = ({
  text,
  position = DEFAULT_LABEL_POSITION,
  fontFamily = defaultFontFamily,
  fontWeight = 700,
  textColor = "#1A1208",
  bgColor = "#F2C14E",
  scale = 1,
  opacity = 1,
}) => {
  const { width, height } = useVideoConfig();
  const fontSize = Math.round(width * 0.062 * scale); // ~36px on a 576px frame

  return (
    <div
      dir="rtl"
      lang="fa"
      style={{
        ...positioned(position, width, height),
        zIndex: 11,
        fontFamily,
        fontWeight,
        fontSize,
        lineHeight: 1,
        color: textColor,
        backgroundColor: bgColor,
        padding: `${Math.round(width * 0.022 * scale)}px ${Math.round(
          width * 0.05 * scale,
        )}px`,
        borderRadius: Math.round(width * 0.032 * scale),
        boxShadow: "0 3px 12px rgba(0, 0, 0, 0.5)",
        opacity,
        whiteSpace: "nowrap",
        pointerEvents: "none",
      }}
    >
      {text}
    </div>
  );
};

/** Re-exported for the render driver / dashboard preview math. */
export const clampPosition = clamp01;
