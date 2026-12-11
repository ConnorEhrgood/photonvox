# Spikes

Throwaway code that answers a question in `docs/SPIKES.md`. Not product code: nothing here is imported by the API, web, agent or gateway.

- `a0-webrtc/`: SPIKES.md §2a. `npm ci && npx esbuild entry.js --bundle --format=iife --outfile=jssip.bundle.js`, `python3 make-tone.py`,
  then `node call.mjs out 9001 '*9196' 8` or `./load.sh 8 OPUS 20`.
- `a0-gateway/`: SPIKES.md §2b. `go run . -ext 9001` (Go in `~/opt/go`), then `node device.mjs in 8` and an originate to
  `user/9001@spike.vox.test`, or `node device.mjs out '*9196' 6`. Uses `a0-webrtc`'s node_modules and tone.wav.
