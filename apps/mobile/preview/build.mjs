#!/usr/bin/env node
// Builds the browser preview of the app's screens: the real screens (../src) compiled for the web with react-native-web, over the same
// fakes the Jest tests use (../__tests__/helpers/harness.ts: fake native modules, a scripted gateway, fake media, a clock moved by hand).
// A look for a reviewer, not a proof of how Android draws. Nothing here is part of the app. docs/A3-ANDROID.md, "The look".
//
//   npm ci && node build.mjs        writes dist/index.html and dist/preview.js
import { build } from 'esbuild'
import { copyFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const require = createRequire(import.meta.url)
const pkg = (name) => dirname(require.resolve(`${name}/package.json`))

export async function buildPreview() {
  mkdirSync(join(HERE, 'dist'), { recursive: true })
  await build({
    entryPoints: [join(HERE, 'src/main.tsx')],
    outfile: join(HERE, 'dist/preview.js'),
    bundle: true,
    format: 'iife',
    platform: 'browser',
    target: 'chrome120',
    jsx: 'automatic',
    sourcemap: 'inline',
    logLevel: 'warning',
    resolveExtensions: ['.web.tsx', '.web.ts', '.web.js', '.tsx', '.ts', '.jsx', '.js', '.json'],
    // One React for the app's files and for react-dom; React Native is react-native-web; the two native-only packages the screens reach are
    // the safe-area context (a stand-in with fixed insets) and nothing else: the hub gets fakes, so WebRTC and NetInfo are never imported.
    alias: {
      react: pkg('react'),
      'react-dom': pkg('react-dom'),
      // react-native-web, through a thin layer that can scale type like Android's font size setting (src/react-native.tsx, ?fontScale=N).
      'react-native': join(HERE, 'src/react-native.tsx'),
      'react-native-web-itself': pkg('react-native-web'),
      'react-native-safe-area-context': join(HERE, 'src/safe-area.tsx'),
      '@photonvox/calling': join(HERE, '../../../packages/calling/src/core/index.ts'),
    },
    // The icons (src/ui/icons/*.png, the ring) go into the bundle as data: addresses; react-native-web's Image tints them like the phone does.
    loader: { '.png': 'dataurl' },
    define: { 'process.env.NODE_ENV': '"production"', __DEV__: 'false', global: 'globalThis' },
  })
  // Android's own typeface, so lines wrap about where they do on a phone (this machine has no Roboto installed).
  const WEIGHTS = [400, 500, 600, 700]
  for (const w of WEIGHTS) copyFileSync(join(pkg('@fontsource/roboto'), `files/roboto-latin-${w}-normal.woff2`), join(HERE, `dist/roboto-${w}.woff2`))
  const faces = WEIGHTS.map((w) => `  @font-face { font-family: Roboto; font-weight: ${w}; font-style: normal; src: url(roboto-${w}.woff2) format("woff2"); }`).join('\n')
  writeFileSync(
    join(HERE, 'dist/index.html'),
    `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhotonVox app preview</title>
<style>
${faces}
  html, body, #root { height: 100%; margin: 0; }
  body { overflow: hidden; font-family: Roboto, "Noto Sans", system-ui, sans-serif; }
  #root { display: flex; }
  /* The browser's own focus ring: a phone draws none, and the field's accent edge is the app's. */
  input:focus, textarea:focus { outline: none; }
  /* The phone's own bars, drawn over the page so overlaps show. Not part of the app. */
  #chrome { position: fixed; inset: 0; pointer-events: none; z-index: 10; font: 500 14px Roboto, system-ui, sans-serif; }
  #chrome .bar { position: absolute; top: 0; left: 0; right: 0; height: var(--top, 40px); display: flex; align-items: center; justify-content: space-between; padding: 0 22px; box-sizing: border-box; }
  #chrome .hole { position: absolute; top: 12px; left: 50%; width: 16px; height: 16px; margin-left: -8px; border-radius: 50%; background: #000; }
  #chrome .pill { position: absolute; bottom: 8px; left: 50%; width: 108px; height: 4px; margin-left: -54px; border-radius: 2px; background: currentColor; opacity: 0.7; }
  /* An older phone (main.tsx, PHONES): no camera hole, and three buttons where the gesture bar would be. */
  #chrome.nohole .hole, #chrome.buttons .pill, #chrome .nav { display: none; }
  #chrome.nohole .bar { padding: 0 12px; font-size: 12px; }
  #chrome.buttons .nav { display: flex; position: absolute; bottom: 0; left: 0; right: 0; height: 48px; align-items: center; justify-content: space-around; padding: 0 44px; box-sizing: border-box; opacity: 0.8; }
  #chrome .nav i { display: block; width: 14px; height: 14px; box-sizing: border-box; }
  #chrome .nav .back { background: currentColor; clip-path: polygon(100% 0, 100% 100%, 8% 50%); }
  #chrome .nav .home { border-radius: 50%; background: currentColor; }
  #chrome .nav .recents { border-radius: 2px; background: currentColor; }
  #chrome .sig { display: flex; gap: 6px; align-items: flex-end; }
  #chrome .sig i { display: block; width: 14px; height: 10px; background: currentColor; clip-path: polygon(100% 0, 100% 100%, 0 100%); }
  #chrome .sig b { display: block; width: 20px; height: 10px; border-radius: 2px; background: currentColor; }
</style>
</head>
<body>
<div id="root"></div>
<div id="chrome"><div class="bar"><span>9:41</span><span class="sig"><i></i><b></b></span></div><div class="hole"></div><div class="pill"></div><div class="nav"><i class="back"></i><i class="home"></i><i class="recents"></i></div></div>
<script src="preview.js"></script>
</body>
</html>
`,
  )
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await buildPreview()
