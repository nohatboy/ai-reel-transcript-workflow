import React from "react";
import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";

import { BRAND_EMBLEM, PAGE_HANDLE, PAGE_NAME_FA } from "./brand";
import { IdentityPill } from "./identity-pill";
import { positioned, type Position } from "../lib/layout";

export type ChannelBadgeProps = {
  /**
   * Element center, normalized [0,1] canvas coordinates (same convention as
   * the thumbnail watermark). Omit to keep the badge's historical fixed
   * top-center look (a full-width flex row pinned near the top).
   */
  position?: Position;
  /** staticFile() name in public/ or a remote URL — default: the brand emblem */
  avatarSrc?: string;
  /** Latin @handle — default: ghessehplus */
  handle?: string;
  /** Persian display name — default: the brand page name */
  nameFa?: string;
  /** Multiplier on the default size */
  scale?: number;
  /** 0..1 */
  opacity?: number;
};

/**
 * The channel badge of the VIDEOS: the identity pill pinned top-center with a
 * 15-frame fade+rise intro. Thumbnails use <Watermark> instead — same pill,
 * but with a configurable position and identity. The shared Vazirmatn font
 * lives in lib/fonts (never re-declare loadFont here).
 *
 * Page-aware: the same watermark settings the thumbnails consume (series page
 * identity + placement from the dashboard) can override every field here —
 * omitted identity fields fall back to the brand defaults, and an omitted
 * position keeps today's fixed top-center look. When a position IS given the
 * pill is placed with positioned() (element CENTER, translate(-50%,-50%)).
 * Remote http(s) avatars already pass through identity-pill.
 */
export const ChannelBadge: React.FC<ChannelBadgeProps & { animated?: boolean }> = ({
  position,
  avatarSrc = BRAND_EMBLEM,
  handle = PAGE_HANDLE,
  nameFa = PAGE_NAME_FA,
  scale = 1,
  opacity = 1,
  animated = false,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();

  const introOpacity = animated
    ? interpolate(frame, [0, 15], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      })
    : 1;
  const translateY = animated
    ? interpolate(frame, [0, 15], [-6, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      })
    : 0;

  // A normalized position wins over the hard-coded top row; the intro rise is
  // appended to positioned()'s translate(-50%,-50%) so the fade+rise intro
  // survives the override.
  const style: React.CSSProperties = position
    ? {
        ...positioned(position, width, height),
        transform: `translate(-50%, -50%) translateY(${translateY}px)`,
        opacity: introOpacity,
        zIndex: 10,
        pointerEvents: "none" as const,
      }
    : {
        position: "absolute" as const,
        left: 0,
        right: 0,
        top: Math.round(height * 0.045),
        display: "flex",
        justifyContent: "center",
        opacity: introOpacity,
        transform: `translateY(${translateY}px)`,
        pointerEvents: "none",
        zIndex: 10,
      };

  return (
    <div style={style}>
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
