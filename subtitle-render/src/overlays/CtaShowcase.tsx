import React from "react";
import { fontFamily } from "../lib/fonts";
import {
  AbsoluteFill,
  interpolate,
  OffthreadVideo,
  random,
  Sequence,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { staticFile } from "remotion";

const GOLD = "#F2C14E";
const DARK = "#1A1208";
const RED = "#E5484D";
const HEART_RED = "#FF3040"; // Instagram like-red

const HEART_PATH =
  "M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z";
const BELL_PATH =
  "M12 22c1.1 0 2-.9 2-2h-4c0 1.1.9 2 2 2zm6-6v-5c0-3.07-1.63-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.64 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z";
const CHECK_PATH = "M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z";
const COMMENT_PATH =
  "M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2z";
const USER_PLUS_PATH =
  "M15 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm-9-2V7H4v3H1v2h3v3h2v-3h3v-2H6zm9 4c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z";

// Small corner chip naming the variant, so the showcase is self-explanatory.
const VariantLabel: React.FC<{ text: string }> = ({ text }) => {
  const { width } = useVideoConfig();
  return (
    <div
      dir="rtl"
      lang="fa"
      style={{
        position: "absolute",
        top: Math.round(width * 0.04),
        left: Math.round(width * 0.04),
        fontFamily,
        fontWeight: 500,
        fontSize: Math.round(width * 0.038),
        color: "rgba(255,255,255,0.92)",
        backgroundColor: "rgba(0,0,0,0.5)",
        padding: `${Math.round(width * 0.016)}px ${Math.round(width * 0.045)}px`,
        borderRadius: 999,
      }}
    >
      {text}
    </div>
  );
};

// ── Variant 1: double-tap heart burst ────────────────────────────────────────
export const DoubleTapHeart: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const cx = width / 2;
  const cy = height * 0.44;

  const pop = spring({ frame, fps, delay: 5, config: { damping: 10, stiffness: 170, mass: 0.5 } });
  // second beat mid-way
  const beat =
    1 +
    0.12 *
      Math.sin(
        interpolate(frame, [55, 60, 65, 70], [0, Math.PI, 2 * Math.PI, 3 * Math.PI], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        }),
      ) *
      (frame >= 55 && frame <= 70 ? 1 : 0);

  const size = Math.round(width * 0.3);

  return (
    <AbsoluteFill>
      {/* two expanding rings */}
      {[10, 18].map((start, i) => {
        const p = interpolate(frame, [start, start + 26], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        return (
          <div
            key={i}
            style={{
              position: "absolute",
              left: cx,
              top: cy,
              width: size * 1.4,
              height: size * 1.4,
              marginLeft: -size * 0.7,
              marginTop: -size * 0.7,
              borderRadius: "50%",
              border: `3px solid ${GOLD}`,
              opacity: (1 - p) * 0.8,
              transform: `scale(${0.5 + p * 1.3})`,
            }}
          />
        );
      })}
      {/* small hearts flying outward — deterministic per index */}
      {[0, 1, 2, 3, 4].map((i) => {
        const p = interpolate(frame, [20, 60], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        if (p <= 0 || p >= 1) return null;
        const angle = -Math.PI / 2 + (i - 2) * 0.55;
        const dist = width * (0.16 + random(`d${i}`) * 0.1) * p;
        const hs = Math.round(width * (0.05 + random(`s${i}`) * 0.035));
        return (
          <svg
            key={i}
            viewBox="0 0 24 24"
            fill={HEART_RED}
            width={hs}
            height={hs}
            style={{
              position: "absolute",
              left: cx + Math.cos(angle) * dist - hs / 2,
              top: cy + Math.sin(angle) * dist - hs / 2,
              opacity: 1 - p,
            }}
          >
            <path d={HEART_PATH} />
          </svg>
        );
      })}
      {/* main heart */}
      <svg
        viewBox="0 0 24 24"
        fill={HEART_RED}
        width={size}
        height={size}
        style={{
          position: "absolute",
          left: cx - size / 2,
          top: cy - size / 2,
          transform: `scale(${pop * beat})`,
          filter: "drop-shadow(0 6px 18px rgba(0,0,0,0.55))",
        }}
      >
        <path d={HEART_PATH} />
      </svg>
      <VariantLabel text="۱ — دابل‌تپ قلب" />
    </AbsoluteFill>
  );
};

// ── Variant 2: follow button morphs to "followed" ───────────────────────────
export const FollowMorph: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, width } = useVideoConfig();
  const fontSize = Math.round(width * 0.07);

  const pop = spring({ frame, fps, delay: 5, config: { damping: 12, stiffness: 190, mass: 0.55 } });
  // tap: quick scale dip at f40, then state swap
  const dip = interpolate(frame, [40, 44, 48], [1, 0.86, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const followed = frame >= 44;
  // celebratory ring on swap
  const ringP = interpolate(frame, [44, 44 + 24], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const pillPad = Math.round(fontSize * 0.42);

  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
      {frame >= 44 && (
        <div
          style={{
            position: "absolute",
            width: fontSize * 7,
            height: fontSize * 2.6,
            borderRadius: 999,
            border: `3px solid ${GOLD}`,
            opacity: (1 - ringP) * 0.8,
            transform: `scale(${0.9 + ringP * 0.5})`,
          }}
        />
      )}
      <div
        dir="rtl"
        lang="fa"
        style={{
          display: "flex",
          alignItems: "center",
          gap: Math.round(fontSize * 0.4),
          padding: `${pillPad}px ${Math.round(fontSize * 0.9)}px`,
          borderRadius: 999,
          backgroundColor: followed ? "rgba(0,0,0,0.62)" : GOLD,
          border: followed ? `2px solid ${GOLD}` : "none",
          transform: `scale(${pop * dip})`,
          boxShadow: "0 4px 16px rgba(0,0,0,0.45)",
        }}
      >
        {followed ? (
          <svg width={fontSize} height={fontSize} viewBox="0 0 24 24" fill={GOLD}>
            <path d={CHECK_PATH} />
          </svg>
        ) : (
          <svg width={fontSize} height={fontSize} viewBox="0 0 24 24" fill={DARK}>
            <path d={USER_PLUS_PATH} />
          </svg>
        )}
        <span
          style={{
            fontFamily,
            fontWeight: 700,
            fontSize,
            lineHeight: 1.1,
            color: followed ? "#FFFFFF" : DARK,
            whiteSpace: "nowrap",
          }}
        >
          {followed ? "فالو شد" : "فالو کن"}
        </span>
      </div>
      <VariantLabel text="۲ — مورف دکمه‌ی فالو" />
    </AbsoluteFill>
  );
};

// ── Variant 3: comment bubble with typing dots, then text ───────────────────
export const TypingComment: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, width } = useVideoConfig();
  const fontSize = Math.round(width * 0.062);

  const pop = spring({ frame, fps, delay: 5, config: { damping: 12, stiffness: 190, mass: 0.55 } });
  const dotsPhase = frame >= 12 && frame < 50;
  const textP = interpolate(frame, [52, 62], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
      <div
        dir="rtl"
        lang="fa"
        style={{
          display: "flex",
          alignItems: "center",
          gap: Math.round(fontSize * 0.45),
          padding: `${Math.round(fontSize * 0.42)}px ${Math.round(fontSize * 0.8)}px`,
          borderRadius: 999,
          backgroundColor: "rgba(0,0,0,0.62)",
          border: "2px solid rgba(242,193,78,0.85)",
          transform: `scale(${pop})`,
          boxShadow: "0 4px 16px rgba(0,0,0,0.45)",
          minWidth: width * 0.55,
          justifyContent: "center",
        }}
      >
        <svg width={Math.round(fontSize * 1.25)} height={Math.round(fontSize * 1.25)} viewBox="0 0 24 24" fill={GOLD}>
          <path d={COMMENT_PATH} />
        </svg>
        {dotsPhase ? (
          <div style={{ display: "flex", gap: Math.round(fontSize * 0.22), alignItems: "flex-end", height: fontSize }}>
            {[0, 1, 2].map((i) => (
              <div
                key={i}
                style={{
                  width: Math.round(fontSize * 0.22),
                  height: Math.round(fontSize * 0.22),
                  borderRadius: "50%",
                  backgroundColor: GOLD,
                  transform: `translateY(${Math.sin((frame - 12 - i * 4) / 3) * 4}px)`,
                  opacity: frame - 12 - i * 4 > 0 ? 1 : 0.25,
                }}
              />
            ))}
          </div>
        ) : (
          <span
            style={{
              fontFamily,
              fontWeight: 700,
              fontSize,
              color: "#FFFFFF",
              opacity: textP,
              transform: `translateY(${(1 - textP) * 8}px)`,
              whiteSpace: "nowrap",
            }}
          >
            کامنت کن
          </span>
        )}
      </div>
      <VariantLabel text="۳ — حباب تایپ" />
    </AbsoluteFill>
  );
};

// ── Variant 4: notification bell shake + badge ──────────────────────────────
export const BellShake: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, width } = useVideoConfig();
  const size = Math.round(width * 0.24);
  const cx = width / 2;
  const cy = useVideoConfig().height * 0.44;

  const pop = spring({ frame, fps, delay: 5, config: { damping: 12, stiffness: 190, mass: 0.55 } });
  // shake: decaying rotation pulses in two bursts
  const shake =
    (frame >= 12 && frame < 34
      ? Math.sin((frame - 12) / 1.6) * 16 * (1 - (frame - 12) / 22)
      : 0) +
    (frame >= 50 && frame < 72
      ? Math.sin((frame - 50) / 1.6) * 16 * (1 - (frame - 50) / 22)
      : 0);
  const badgePop = spring({ frame, fps, delay: 25, config: { damping: 10, stiffness: 220, mass: 0.45 } });

  return (
    <AbsoluteFill>
      <div
        style={{
          position: "absolute",
          left: cx - size / 2,
          top: cy - size / 2,
          transform: `scale(${pop}) rotate(${shake}deg)`,
          transformOrigin: "50% 20%",
          filter: "drop-shadow(0 6px 18px rgba(0,0,0,0.55))",
        }}
      >
        <svg width={size} height={size} viewBox="0 0 24 24" fill={GOLD}>
          <path d={BELL_PATH} />
        </svg>
        <div
          style={{
            position: "absolute",
            top: -Math.round(size * 0.06),
            right: -Math.round(size * 0.06),
            width: Math.round(size * 0.34),
            height: Math.round(size * 0.34),
            borderRadius: "50%",
            backgroundColor: RED,
            display: "flex",
            justifyContent: "center",
            alignItems: "center",
            transform: `scale(${badgePop})`,
            border: "2px solid rgba(255,255,255,0.95)",
          }}
        >
          <span
            style={{
              fontFamily,
              fontWeight: 700,
              fontSize: Math.round(size * 0.18),
              color: "#FFFFFF",
            }}
          >
            ۱
          </span>
        </div>
      </div>
      <VariantLabel text="۴ — زنگ اعلان" />
    </AbsoluteFill>
  );
};

// Showcase reel: 4 variants × 3s over ep03 footage. Render as MP4 to review.
// FadeEdges smooths every segment boundary — without it the overlay vanishes
// in one frame and the next pops in, which reads as a video jump.
const SEG = 90;
const FadeEdges: React.FC<{
  readonly durationInFrames: number;
  readonly children: React.ReactNode;
}> = ({ durationInFrames, children }) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(
    frame,
    [0, 4, durationInFrames - 8, durationInFrames - 1],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  return <AbsoluteFill style={{ opacity }}>{children}</AbsoluteFill>;
};

export const CtaShowcase: React.FC = () => {
  const variants: readonly React.FC[] = [
    DoubleTapHeart,
    FollowMorph,
    TypingComment,
    BellShake,
  ];
  return (
    <AbsoluteFill style={{ backgroundColor: "#000" }}>
      <OffthreadVideo
        src={staticFile("ep03.mp4")}
        style={{ width: "100%", height: "100%" }}
      />
      {variants.map((Variant, i) => (
        <Sequence key={i} from={i * SEG} durationInFrames={SEG}>
          <FadeEdges durationInFrames={SEG}>
            <Variant />
          </FadeEdges>
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};
