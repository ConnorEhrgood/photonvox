# Spikes

Throwaway code that answers a question in `docs/SPIKES.md`. Not product code: nothing here is imported by the API, web, agent or gateway.

- `a0-webrtc/`: SPIKES.md §2a. `npm ci && npx esbuild entry.js --bundle --format=iife --outfile=jssip.bundle.js`, `python3 make-tone.py`,
  then `node call.mjs out 9001 '*9196' 8` or `./load.sh 8 OPUS 20`.
