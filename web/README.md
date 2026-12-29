# web: the PhotonVox web app

React 19, TypeScript and Vite. It serves customers, partners and Photon staff from one build, and holds the browser softphone.

| Path | What |
|---|---|
| `src/pages/` | A file per page, tests beside them |
| `src/components/`, `src/phones/`, `src/lib/` | Shared parts, the enrollment and scanner, helpers |
| `src/calling/` | The softphone's pages on top of `@photonvox/calling`, read from `packages/calling/src` through an alias |
| `src/api/`, `src/auth/`, `src/config.ts` | The API client, sign-in, build-time settings (`VITE_…`) |
| `src/shell/`, `src/ph-auth/`, `src/tokens.css`, `src/ph-base.css`, `src/ph-components.css` | Vendored from the `photon-ui` repository. Never edited here; `scripts/test-all.sh` and the deploy refuse an edited copy |
| `scripts/` | Screenshots of every page with made-up answers (`scripts/fixtures/`), and browser checks |
| `Dockerfile`, `nginx.conf` | The production image, built from the repository's root; it writes the Content-Security-Policy |

```bash
npm ci
npm run dev                               # port 5183
npx tsc --noEmit -p tsconfig.app.json
npx vitest run                            # --coverage adds the ratchet
node scripts/screenshots.mjs [name]       # into web/screenshots/ (git-ignored), three sizes
```

A page that changes is looked at in all three sizes before it is merged. The names, numbers, tokens (`pvx_console_…`) and passwords in `scripts/fixtures/` are invented and open nothing.
Running against an API, and the softphone without a gateway: [DEV.md](../docs/DEV.md).
