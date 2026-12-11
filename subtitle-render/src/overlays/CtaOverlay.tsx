import React from "react";
import { fontFamily } from "../lib/fonts";
import {
  AbsoluteFill,
  interpolate,
  OffthreadVideo,
  Sequence,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { staticFile } from "remotion";

// Fade wrapper for overlays placed with <Sequence>: soft entrance/exit so the
// chips never hard-cut against the footage.
export const FadeEdges: React.FC<{
  readonly durationInFrames: number;
  readonly children: React.ReactNode;
}> = ({ durationInFrames, children }) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(
    frame,
    [0, 4, durationInFrames - 12, durationInFrames - 1],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  return <AbsoluteFill style={{ opacity }}>{children}</AbsoluteFill>;
};

const GOLD = "#F2C14E";
const HEART_PATH =
  "M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z";
const DARK = "#1A1208";
const HEART_RED = "#FF3040"; // Instagram like-red

// Call-to-action overlay: «فالو کن / لایک کن / کامنت کن» chips that pop in
// one by one with a spring bounce. Pure Remotion (no external assets), so it
// inherits the brand font + gold and renders deterministically everywhere.
// Place it with <Sequence from={...}> to choose when it appears in an episode.

const HeartIcon: React.FC<{ size: number }> = ({ size }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={HEART_RED}>
    <path d={HEART_PATH} />
  </svg>
);

const CommentIcon: React.FC<{ size: number }> = ({ size }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={GOLD}>
    <path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2z" />
  </svg>
);

const UserPlusIcon: React.FC<{ size: number; color: string }> = ({
  size,
  color,
}) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={color}>
    <path d="M15 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm-9-2V7H4v3H1v2h3v3h2v-3h3v-2H6zm9 4c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z" />
  </svg>
);

type CtaItem = {
  readonly label: string;
  readonly icon: "user" | "heart" | "comment";
  readonly primary?: boolean;
};

const ITEMS: readonly CtaItem[] = [
  { label: "فالو کن", icon: "user", primary: true },
  { label: "لایک کن", icon: "heart" },
  { label: "کامنت کن", icon: "comment" },
];

const Chip: React.FC<{ item: CtaItem; index: number }> = ({ item, index }) => {
  const frame = useCurrentFrame();
  const { fps, width } = useVideoConfig();
  const fontSize = Math.round(width * 0.062); // ~36px
  const iconSize = Math.round(fontSize * 1.25);

  // Staggered spring pop-in: each chip lands ~7 frames after the previous.
  const scale = spring({
    frame,
    fps,
    delay: index * 7,
    config: { damping: 11, stiffness: 190, mass: 0.55 },
  });

  return (
    <div
      dir="rtl"
      lang="fa"
      style={{
        display: "flex",
        alignItems: "center",
        gap: Math.round(fontSize * 0.45),
        transform: `scale(${scale})`,
        opacity: Math.min(1, scale * 2),
        padding: `${Math.round(fontSize * 0.38)}px ${Math.round(fontSize * 0.72)}px`,
        borderRadius: 999,
        backgroundColor: item.primary ? GOLD : "rgba(0, 0, 0, 0.62)",
        border: item.primary ? "none" : "2px solid rgba(242, 193, 78, 0.85)",
        boxShadow: "0 4px 16px rgba(0, 0, 0, 0.45)",
      }}
    >
      <span style={{ display: "flex", alignItems: "center" }}>
        {item.icon === "user" ? (
          <UserPlusIcon size={iconSize} color={DARK} />
        ) : item.icon === "heart" ? (
          <HeartIcon size={iconSize} />
        ) : (
          <CommentIcon size={iconSize} />
        )}
      </span>
      <span
        style={{
          fontFamily,
          fontWeight: 700,
          fontSize,
          lineHeight: 1.1,
          color: item.primary ? DARK : "#FFFFFF",
          textShadow: item.primary ? "none" : "0 1px 3px rgba(0, 0, 0, 0.9)",
          whiteSpace: "nowrap",
        }}
      >
        {item.label}
      </span>
    </div>
  );
};

// Full overlay: centered column of chips. Wrap in <Sequence from={...}> to
// choose when it appears; the chips pop in over ~0.5s and then hold.
export const CtaOverlay: React.FC = () => {
  const { width } = useVideoConfig();

  return (
    <AbsoluteFill
      style={{
        justifyContent: "center",
        alignItems: "center",
        pointerEvents: "none",
        zIndex: 20,
      }}
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: Math.round(width * 0.035),
        }}
      >
        {ITEMS.map((item, i) => (
          <Chip key={item.label} item={item} index={i} />
        ))}
      </div>
    </AbsoluteFill>
  );
};

// Demo composition: the overlay over a real episode, appearing at 0.7s for
// ~4s — once the look is approved, add a <Sequence> per episode instead.
export const CtaDemo: React.FC = () => {
  return (
    <AbsoluteFill style={{ backgroundColor: "#000" }}>
      {/* OffthreadVideo: frame-exact extraction — <Video> from @remotion/media
          skipped a frame right when the overlay mounts */}
      <OffthreadVideo
        src={staticFile("ep03.mp4")}
        style={{ width: "100%", height: "100%" }}
      />
      <Sequence from={20} durationInFrames={130}>
        <CtaOverlay />
      </Sequence>
    </AbsoluteFill>
  );
};
