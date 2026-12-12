import { type Caption } from "@remotion/captions";
import React from "react";
import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";

import { fontFamily } from "../lib/fonts";

const RTL = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/;

/**
 * Persian subtitles for the episode videos: parses the SRT, shows exactly the
 * cues active at the current frame (classic drama-subtitle behavior) in a
 * white pill with a gentle fade+rise, auto-detecting paragraph direction so a
 * Latin-first line still renders correctly. Extracted out of SubtitledEpisode
 * so that file is composition assembly, not subtitle layout.
 */
export const PersianSubtitles: React.FC<{
  readonly captions: Caption[] | null;
}> = ({ captions }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();

  if (!captions) return null;

  const currentTimeMs = (frame / fps) * 1000;

  // Cues active at this frame. Classic drama-subtitle behavior:
  // show exactly what the SRT says is on screen right now.
  const active = captions.filter(
    (c) => currentTimeMs >= c.startMs && currentTimeMs < c.endMs,
  );
  if (active.length === 0) return null;

  // Take the earliest active cue's start as the fade-in anchor so the whole
  // (possibly multi-cue) line appears together.
  const startMs = Math.min(...active.map((c) => c.startMs));
  const startFrame = Math.round((startMs / 1000) * fps);
  const localFrame = frame - startFrame;

  // Gentle ease-in (opacity + rise), no pop: professional subtitle feel.
  const opacity = interpolate(localFrame, [0, 6], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const translateY = interpolate(localFrame, [0, 6], [8, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  // Join active cues; SRT text may contain \n between lines.
  const text = active.map((c) => c.text.trim()).join("\n");
  // Base direction from the words, per the Remotion Arabic-text guidance:
  // captions can start with a Latin name while still being Persian overall.
  const words = text.split(/\s+/).filter(Boolean);
  const isRtl = words.filter((w) => RTL.test(w)).length > words.length / 2;

  // Keep the Persian subtitle below source-language captions and above
  // Instagram Reels' bottom UI, which covers roughly 18% of the frame.
  // 18.5% from the bottom: slightly lower than before, still clear of the UI.
  const sideMargin = Math.round(width * 0.07);
  const fontSize = Math.round(width * 0.052); // ~30px on a 576px-wide frame

  return (
    <div
      style={{
        position: "absolute",
        left: sideMargin,
        right: sideMargin,
        bottom: Math.round(height * 0.185),
        display: "flex",
        justifyContent: "center",
        opacity,
        transform: `translateY(${translateY}px)`,
        pointerEvents: "none",
        zIndex: 10,
      }}
    >
      <div
        dir={isRtl ? "rtl" : "ltr"}
        lang="fa"
        style={{
          fontFamily,
          fontWeight: 500,
          fontSize,
          lineHeight: 1.45,
          color: "#111111",
          textAlign: "center",
          whiteSpace: "pre-line",
          padding: `${Math.round(fontSize * 0.4)}px ${Math.round(
            fontSize * 0.6,
          )}px`,
          backgroundColor: "#FFFFFF",
          borderRadius: Math.round(fontSize * 0.42),
          boxShadow: "0 2px 10px rgba(0, 0, 0, 0.35)",
          maxWidth: "100%",
        }}
      >
        {text}
      </div>
    </div>
  );
};
