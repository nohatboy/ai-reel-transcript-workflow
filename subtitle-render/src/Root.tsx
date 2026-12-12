import React from "react";
import { Composition, Folder, type CalculateMetadataFunction } from "remotion";

import { SubtitledEpisode, type EpisodeProps } from "./episodes/SubtitledEpisode";
import { Thumbnail, type ThumbnailProps } from "./thumbnails/Thumbnail";
import { StoryFrame, type StoryFrameProps } from "./stories/StoryFrame";
import { CtaDemo } from "./overlays/CtaOverlay";
import { CtaShowcase } from "./overlays/CtaShowcase";
import { LottieDemo } from "./overlays/LottieDemo";

// All videos and thumbnails are 576x1004 @30fps vertical. There is ONE generic
// composition for episodes and ONE for thumbnails — every episode is rendered
// by passing its props from the driver (CLI --props or the dashboard render
// settings) instead of adding a new <Composition> per episode:
//
//   npx remotion render Episode out/ep25-subtitled.mp4 --gl=angle \
//     --browser-executable="C:\Program Files\Google\Chrome\Application\chrome.exe" \
//     --props='{"videoSrc":"ep25.mp4","srtSrc":"ep25.fa.srt","durationSec":69.24,"ctaFromFrame":1727}'
//
//   npx remotion still Thumbnail out/thumbnail-ep25-fa.png --gl=angle \
//     --browser-executable="C:\Program Files\Google\Chrome\Application\chrome.exe" \
//     --props='{"bgSrc":"thumb-bg-ep01-clean.png","label":{"text":"قسمت بیست‌وپنجم"}}'
//
// durationSec = the source video's probe duration; calculateMetadata turns it
// into durationInFrames so the single composition fits any episode.
// No watermark by default; opt in per-render with "showBadge": true in --props.
//
// Compositions are grouped with <Folder> (names are ASCII-only by rule) so the
// Studio sidebar stays navigable as more compositions are added — add a new
// <Composition> inside the matching folder.

const calculateEpisodeMetadata: CalculateMetadataFunction<EpisodeProps> = ({
  props,
}) => ({
  durationInFrames: Math.round((props.durationSec ?? 10) * 30),
  fps: 30,
  width: 576,
  height: 1004,
});

// Story: a still (durationInFrames=1) unless durationSec is set — then it is
// a VIDEO story (text animations + mixed music play; ≤60s per Zernio's cap)
const calculateStoryMetadata: CalculateMetadataFunction<StoryFrameProps> = ({
  props,
}) => ({
  durationInFrames: props.durationSec ? Math.round(props.durationSec * 30) : 1,
  fps: 30,
  width: 1080,
  height: 1920,
});

const thumbnailDefaults: ThumbnailProps = {
  bgSrc: "thumb-bg-ep01-clean.png",
  label: { text: "قسمت اول" },
  // {} = brand-default watermark (emblem + @ghessehplus + قصه پلاس, top-center)
  watermark: {},
};

// Story preview: new-episode promo — cover + «قسمت جدید» + the account
// mention. The mention layer's normalized x/y is EXACTLY what goes into
// Zernio's platformSpecificData.userTags (see storyUserTags()).
const storyDefaults: StoryFrameProps = {
  bgSrc: "story-bg-proof.png",
  bgDim: 0.3,
  layers: [
    { type: "text", text: "قسمت جدید منتشر شد 🔥", y: 0.33, size: 64, style: "strong", maxW: 0.9 },
    { type: "mention", handle: "ghessehplus", x: 0.5, y: 0.46, size: 46 },
    { type: "text", text: "بقیهٔ قسمت‌ها توی پیج 👇", y: 0.74, size: 58, maxW: 0.9 },
  ],
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Folder name="Stories">
        <Composition
          id="Story"
          component={StoryFrame}
          durationInFrames={1}
          fps={30}
          width={1080}
          height={1920}
          defaultProps={storyDefaults}
          calculateMetadata={calculateStoryMetadata}
        />
      </Folder>
      <Folder name="Thumbnails">
        <Composition
          id="Thumbnail"
          component={Thumbnail}
          durationInFrames={1}
          fps={30}
          width={576}
          height={1004}
          defaultProps={thumbnailDefaults}
        />
      </Folder>
      <Folder name="Episodes">
        <Composition
          id="Episode"
          component={SubtitledEpisode}
          durationInFrames={300}
          fps={30}
          width={576}
          height={1004}
          defaultProps={{
            videoSrc: "ep01.mp4",
            srtSrc: "ep01.fa.srt",
            durationSec: 10,
          }}
          calculateMetadata={calculateEpisodeMetadata}
        />
      </Folder>
      <Folder name="Demos">
        {/* CTA overlay demo: follow/like/comment chips over ep03 footage */}
        <Composition
          id="CtaDemo"
          component={CtaDemo}
          durationInFrames={150}
          fps={30}
          width={576}
          height={1004}
        />
        {/* Lottie path demo: ready-made animation JSON via @remotion/lottie */}
        <Composition
          id="LottieDemo"
          component={LottieDemo}
          durationInFrames={90}
          fps={30}
          width={576}
          height={1004}
        />
        {/* Showcase reel: 4 CTA animation variants × 3s over ep03 footage */}
        <Composition
          id="CtaShowcase"
          component={CtaShowcase}
          durationInFrames={360}
          fps={30}
          width={576}
          height={1004}
        />
      </Folder>
    </>
  );
};
