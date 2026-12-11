import { fontFamily } from "./local-fonts"

// “Use the Vazirmatn we bundle in public/ — see src/lib/local-fonts.ts.
// The fonts.gstatic.com download above is flaky (GCP edge can take > 30s and
// Remotion's default delayRender timeout is 30s → the whole still/video render
// dies with Timeout(30000ms)), so every render reads the local copy instead.”
//
// ONE loadFont source for the whole project — every component takes its
// fontFamily from here. A refactor that dropped the shared export crashed
// renders with "fontFamily is not defined", so never duplicate this call.
export { fontFamily }

