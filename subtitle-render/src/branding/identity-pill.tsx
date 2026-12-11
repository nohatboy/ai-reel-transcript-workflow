import React from "react";
import { Img, staticFile, useVideoConfig } from "remotion";

import { fontFamily } from "../lib/fonts";

export type IdentityPillProps = {
  /** Avatar image — a staticFile() name in public/ (e.g. "brand-emblem.png") or a remote URL */
  avatarSrc: string;
  /** Latin @handle, e.g. "ghessehplus" */
  handle: string;
  /** Persian display name, e.g. «قصه پلاس» */
  nameFa: string;
  /** Multiplier on the default size */
  scale?: number;
  /** 0..1 */
  opacity?: number;
};

/**
 * Avatar + @handle + Persian-name pill — the ONE identity visual shared by the
 * video ChannelBadge and the thumbnail Watermark so the branding never drifts
 * between the two formats. Sizes are derived from the canvas width so it
 * renders identically at any resolution.
 */
export const IdentityPill: React.FC<IdentityPillProps> = ({
  avatarSrc,
  handle,
  nameFa,
  scale = 1,
  opacity = 1,
}) => {
  const { width } = useVideoConfig();

  const logoSize = Math.round(width * 0.1 * scale); // ~58px on a 576px-wide frame
  const badgeFontSize = Math.round(width * 0.042 * scale); // ~24px

  // Remote URLs (e.g. an Instagram profile picture straight from the Zernio
  // account discovery) pass through; everything else is a public/ asset.
  const avatarUrl =
    avatarSrc.startsWith("http://") || avatarSrc.startsWith("https://")
      ? avatarSrc
      : staticFile(avatarSrc);

  return (
    <div
      dir="ltr"
      style={{
        display: "flex",
        alignItems: "center",
        gap: Math.round(badgeFontSize * 0.4),
        padding: `${Math.round(badgeFontSize * 0.18)}px ${Math.round(
          badgeFontSize * 0.6,
        )}px ${Math.round(badgeFontSize * 0.18)}px ${Math.round(
          badgeFontSize * 0.28,
        )}px`,
        backgroundColor: "rgba(0, 0, 0, 0.38)",
        borderRadius: 999,
        boxShadow: "0 2px 10px rgba(0, 0, 0, 0.3)",
        opacity,
      }}
    >
      <Img
        src={avatarUrl}
        style={{
          width: logoSize,
          height: logoSize,
          borderRadius: "50%",
          objectFit: "cover",
          border: "2px solid rgba(255, 255, 255, 0.9)",
        }}
      />
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "flex-start",
          lineHeight: 1.2,
        }}
      >
        <span
          style={{
            fontFamily,
            fontWeight: 700,
            fontSize: badgeFontSize,
            color: "#FFFFFF",
            textShadow: "0 1px 3px rgba(0, 0, 0, 0.9)",
            whiteSpace: "nowrap",
          }}
        >
          @{handle}
        </span>
        <span
          dir="rtl"
          lang="fa"
          style={{
            fontFamily,
            fontWeight: 500,
            fontSize: Math.round(badgeFontSize * 0.72),
            color: "#F2C14E",
            textShadow: "0 1px 3px rgba(0, 0, 0, 0.9)",
            whiteSpace: "nowrap",
          }}
        >
          {nameFa}
        </span>
      </div>
    </div>
  );
};
