import { parseSrt, type Caption } from "@remotion/captions";
import React, { useCallback, useEffect, useState } from "react";
import { OffthreadVideo, Sequence, staticFile, useDelayRender } from "remotion";

import { ChannelBadge, type ChannelBadgeProps } from "../branding/ChannelBadge";
import { CtaOverlay, FadeEdges } from "../overlays/CtaOverlay";
import { PersianSubtitles } from "./PersianSubtitles";

export type EpisodeProps = {
  readonly videoSrc: string;
  readonly srtSrc: string;
  /** Probe duration of the source video (seconds); drives durationInFrames
   *  via calculateMetadata in Root.tsx. Part of the type so defaultProps
   *  typecheck — the composition's real duration comes from calculateMetadata. */
  readonly durationSec?: number;
  /** Frame at which the follow/like/comment CTA appears; omit for no CTA. */
  readonly ctaFromFrame?: number;
  /** Show the channel badge (emblem + @handle). Off by default for a clean
   *  export; opt in per-render with showBadge: true. Stays the master switch
   *  for the badge below. */
  readonly showBadge?: boolean;
  /**
   * Page-aware channel badge — the series page settings + page identity flow
   * through here: this is the watermark settings shared with the thumbnails
   * (position / avatarSrc / handle / nameFa / scale / opacity). Every field
   * is optional — omitted identity fields fall back to the brand defaults
   * (src/branding/brand.ts) and an omitted position keeps the fixed
   * top-center look. Only rendered while showBadge !== false; pass null to
   * render the plain brand-default badge.
   */
  readonly badge?: ChannelBadgeProps | null;
};

export const SubtitledEpisode: React.FC<EpisodeProps> = ({
  videoSrc,
  srtSrc,
  ctaFromFrame,
  showBadge = false,
  badge,
}) => {
  const [captions, setCaptions] = useState<Caption[] | null>(null);
  const { delayRender, continueRender, cancelRender } = useDelayRender();
  const [handle] = useState(() => delayRender("Loading subtitles"));

  // SRT cue indexes sometimes use Persian/Arabic-Indic digits, which strict
  // parsers reject (zero cues). Normalize digit-only lines to ASCII first.
  const normalizeCueDigits = (value: string): string =>
    value.replace(/^[٠-٩۰-۹]+(\s*)$/gm, (match) =>
      match.replace(/[٠-٩۰-۹]/g, (d) => {
        const fa = "۰۱۲۳۴۵۶۷۸۹".indexOf(d);
        return String(fa >= 0 ? fa : "٠١٢٣٤٥٦٧٨٩".indexOf(d));
      }),
    );

  const fetchCaptions = useCallback(async () => {
    try {
      const response = await fetch(staticFile(srtSrc));
      const text = normalizeCueDigits(await response.text());
      const { captions: parsed } = parseSrt({ input: text });
      // Drop empty-text cues (e.g. a non-speech audio artifact the model left
      // without a translation) — an empty cue draws a blank pill mid-video.
      const captions = parsed.filter((c) => c.text.trim().length > 0);
      // parseSrt (non-strict) silently returns [] when the FIRST cue index is
      // not ASCII digits (e.g. Persian ۱) — that used to produce a successful
      // render with zero subtitles. Fail loudly instead.
      if (captions.length === 0) {
        throw new Error(
          `SRT parsed to zero cues: ${srtSrc}. Likely non-ASCII cue indices or a malformed file.`,
        );
      }
      setCaptions(captions);
      continueRender(handle);
    } catch (e) {
      cancelRender(e);
    }
  }, [srtSrc, continueRender, cancelRender, handle]);

  useEffect(() => {
    fetchCaptions();
  }, [fetchCaptions]);

  return (
    <>
      {/* OffthreadVideo: frame-exact — required now that the CTA Sequence
          mounts mid-render (the <Video> tag skipped a frame at such mounts) */}
      <OffthreadVideo
        src={staticFile(videoSrc)}
        style={{ width: "100%", height: "100%" }}
      />
      {showBadge && <ChannelBadge animated {...(badge ?? {})} />}
      <PersianSubtitles captions={captions} />
      {ctaFromFrame !== undefined && (
        <Sequence from={ctaFromFrame} durationInFrames={140}>
          <FadeEdges durationInFrames={140}>
            <CtaOverlay />
          </FadeEdges>
        </Sequence>
      )}
    </>
  );
};
