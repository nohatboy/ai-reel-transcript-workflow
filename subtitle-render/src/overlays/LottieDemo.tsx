import { Lottie, LottieAnimationData } from "@remotion/lottie";
import React, { useEffect, useState } from "react";
import { fontFamily } from "../lib/fonts";
import {
  AbsoluteFill,
  cancelRender,
  continueRender,
  delayRender,
  staticFile,
  useVideoConfig,
} from "remotion";

// Demo of the Lottie path: a ready-made animation JSON (from LottieFiles)
// played via @remotion/lottie, paired with our Persian caption. Swap the JSON
// for any animation the user picks on lottiefiles.com — the wiring stays same.
export const LottieDemo: React.FC = () => {
  const [handle] = useState(() => delayRender("Loading Lottie animation"));
  const [animationData, setAnimationData] =
    useState<LottieAnimationData | null>(null);
  const { width } = useVideoConfig();

  useEffect(() => {
    fetch(staticFile("cta-heart.json"))
      .then((r) => r.json())
      .then((json) => {
        setAnimationData(json);
        continueRender(handle);
      })
      .catch((err) => cancelRender(err));
  }, [handle]);

  if (!animationData) {
    return null;
  }

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#101014",
        justifyContent: "center",
        alignItems: "center",
        gap: Math.round(width * 0.03),
      }}
    >
      <Lottie animationData={animationData} style={{ width: width * 0.55 }} />
      <div
        dir="rtl"
        lang="fa"
        style={{
          fontFamily,
          fontWeight: 700,
          fontSize: Math.round(width * 0.075),
          color: "#FFFFFF",
        }}
      >
        این از مسیر Lottie است!
      </div>
    </AbsoluteFill>
  );
};
