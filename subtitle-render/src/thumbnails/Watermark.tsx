import React from "react";
import { useVideoConfig } from "remotion";

import { BRAND_EMBLEM, PAGE_HANDLE, PAGE_NAME_FA } from "../branding/brand";
import { IdentityPill } from "../branding/identity-pill";
import { positioned, type Position } from "../lib/layout";

export type WatermarkProps = {
  /** Element center, normalized; default: top-center (matches the video badge) */
  position?: Position;
  /** staticFile() name or remote URL — default: the brand emblem */
  avatarSrc?: string;
  /** Latin @handle — default: ghessehplus */
  handle?: string;
  /** Persian display name — default: قصه پلاس */
  nameFa?: string;
  /** Multiplier on the default size */
  scale?: number;
  /** 0..1 */
  opacity?: number;
};

/** Default watermark position: top-center, like the video channel badge. */
export const DEFAULT_WATERMARK_POSITION: Position = { x: 0.5, y: 0.06 };

/**
 * The account watermark — avatar + @handle + Persian name, positionable.
 * One of the three building blocks of the Thumbnail composition. Omitted
 * identity fields fall back to the brand defaults, so `<Watermark />` renders
 * the standard branding while a social page's own identity can be dropped in
 * from the dashboard settings.
 */
export const Watermark: React.FC<WatermarkProps> = ({
  position = DEFAULT_WATERMARK_POSITION,
  avatarSrc = BRAND_EMBLEM,
  handle = PAGE_HANDLE,
  nameFa = PAGE_NAME_FA,
  scale = 1,
  opacity = 1,
}) => {
  const { width, height } = useVideoConfig();

  return (
    <div
      style={{
        ...positioned(position, width, height),
        zIndex: 12,
        pointerEvents: "none",
      }}
    >
      <IdentityPill
        avatarSrc={avatarSrc}
        handle={handle}
        nameFa={nameFa}
        scale={scale}
        opacity={opacity}
      />
    </div>
  );
};
