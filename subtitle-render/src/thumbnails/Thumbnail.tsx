import React from "react";
import { Img, staticFile } from "remotion";

import { EpisodeLabel, type EpisodeLabelProps } from "./EpisodeLabel";
import { Watermark, type WatermarkProps } from "./Watermark";

export type ThumbnailProps = {
  /**
   * Background artwork — a staticFile() name in public/ (e.g.
   * "thumb-bg-ep01-clean.png") or a remote URL. The render driver may also
   * copy a series cover into public/ before rendering.
   */
  bgSrc: string;
  /** «قسمت N» label — text + font + colors + position */
  label: EpisodeLabelProps;
  /** Account watermark; pass null/undefined to render none. Every field optional. */
  watermark?: WatermarkProps | null;
};

/**
 * THE episode thumbnail: series artwork + the «قسمت N» label + the account
 * watermark. Fully prop-driven so the dashboard's drama_render_settings can
 * configure it per series — render with:
 *
 *   npx remotion still Thumbnail out/thumbnail-ep25-fa.png \
 *     --props='{"bgSrc":"thumb-bg-ep01-clean.png","label":{"text":"قسمت بیست‌وپنجم"}}'
 */
export const Thumbnail: React.FC<ThumbnailProps> = ({ bgSrc, label, watermark }) => {
  const isUrl = bgSrc.startsWith("http://") || bgSrc.startsWith("https://");

  return (
    <div
      style={{
        position: "relative",
        width: "100%",
        height: "100%",
        overflow: "hidden",
        backgroundColor: "#000",
      }}
    >
      <Img
        src={isUrl ? bgSrc : staticFile(bgSrc)}
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          objectFit: "cover",
        }}
      />
      <EpisodeLabel {...label} />
      {watermark ? <Watermark {...watermark} /> : null}
    </div>
  );
};
