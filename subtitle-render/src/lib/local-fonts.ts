import { staticFile, continueRender, delayRender } from "remotion"
import { loadFont } from "@remotion/fonts"

/**
 * Vazirmatn — the variable font (wght 100..900, arabic subset = full Persian
 * coverage) read from `subtitle-render/public/fonts/` instead of
 * `https://fonts.gstatic.com/` (the remote fetch hangs the render browser and
 * kills renders with a 30s delayRender timeout).
 *
 * Registered through the OFFICIAL `@remotion/fonts` loader (024-era switch):
 * works under Remotion AND under Kinetograph, whose engine maps the package —
 * the previous NoReactInternals.fetchFontData dance broke under Kinetograph's
 * remotion shim ("fetchFontData is not a function").
 */
const FONT_FAMILY = "Vazirmatn"
const fontUrl = staticFile("fonts/Vazirmatn.woff2")

const handle = delayRender(`loadLocalFont ${FONT_FAMILY}`)
loadFont({ family: FONT_FAMILY, url: fontUrl, weight: "100 900", style: "normal" })
  .catch((err) => {
    // a missing local file must not fail the render — let the fallback font show
    console.warn("Vazirmatn load failed, falling back:", err)
  })
  .finally(() => continueRender(handle))

export const fontFamily = FONT_FAMILY
