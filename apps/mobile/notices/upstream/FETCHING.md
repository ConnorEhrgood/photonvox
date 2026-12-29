# The code inside what the app ships, and its license texts (notices/upstream)

`scripts/make-notices.mjs` writes the app's open-source notices from what ships: the npm packages of the JavaScript bundle, the Maven
modules of the release builds (`notices/android.json`) and the icons. Some of what ships holds other projects' code that no package
metadata names: WebRTC's library holds BoringSSL, Opus and more; React Native's libraries hold folly and boost; a few JavaScript files
are copies of other authors' code. This folder names that code, with each project's own license text, so the list is complete.

- `manifest.json` says, per library and per file, which projects are inside, with their license id, the texts below and, in
  `sources`, where each text came from: the URL, the tag or commit, the sha256 and the day it was fetched. `hosts` holds the version
  of each library the manifest was made for; `libs` names the component of every `.so` either release carries (the release with
  push has one more than the one without: `libdatastore_shared_counter.so`, from androidx.datastore).
- Each folder holds one project's texts, exactly as fetched (or, where `url` starts with `local:`, as copied from a file on this
  machine that is named there).
- `make-notices.mjs` reads only these files: it never goes to the network, and `--check` needs none. It fails (and so do the tests and
  `build-release-apk.sh`) when a text no longer has the sha256 the manifest records, when a release has a `.so` the manifest does not
  account for (or gives to a component that does not carry it), when a library's version is not the one the manifest was made for (each
  version, where the two releases carry two), and when a bundled file carries another author's notice, or credits code from elsewhere
  ("borrows heavily from", "based on ... by", "posted at"), that the manifest does not name.
- An item marked `open` (no license text could be had) is listed, with why, and the release build refuses it (`--release`) until a
  person writes `"allowed": "<who, when, why>"` beside it. A license whose project keeps its notice only inside code files may take the
  SPDX License List's text of that license (`spdx-dtoa/`), with a `refNote` that the shipped copy's own words were not compared.

## When a library changes version (or a new one ships): do it again

1. **Find what is inside**, from evidence, not memory: `llvm-strings` (the NDK has it) on each `.so` of the APK's `lib/<abi>/`,
   looking for project paths (`third_party/<name>`), version banners (`WebM Project VP9 Encoder v1.17.0`), function and symbol names
   and copyright lines; the AAR's own entries; the version pins of the host (React Native's `gradle/libs.versions.toml`, Hermes'
   tag in `node_modules/react-native/sdks/.hermesv1version`). For JavaScript, `make-notices.mjs` names every bundled file with a comment
   that credits another author. Check the release with push too: its modules can bring a `.so` of their own (`notices/android.json`
   `libs.push`).
2. **Fetch each project's license text files only** (LICENSE, COPYING, NOTICE, PATENTS, AUTHORS, a project's own list of third-party
   licenses), one file per `curl`, from the project's own site or official source host, at the version that ships:
   - GitHub: `https://raw.githubusercontent.com/<org>/<repo>/<tag>/<path>`
   - googlesource (WebRTC, Chromium, BoringSSL, libvpx, libaom, libyuv, the Android toolchain's LLVM):
     `https://<host>.googlesource.com/<repo>/+/<ref>/<path>?format=TEXT` answers base64: decode it (`base64 -d`).
   - Never code, build files, archives, binaries or package installs. A notice that exists only inside an archive stays open.
3. **Record each file** in `sources` (URL, tag or commit, sha256 of the file as committed, the day), and the project in `embedded`
   (name, version, what it is part of, the library, the license id the text states, the files; `refNote` when the ref is not exactly
   the shipped version, and why). Set `hosts` to the new versions.
4. Run `node scripts/make-notices.mjs --android` (it asks Gradle and reads the debug APK), then `npm test`, and commit the texts, the
   manifest, `notices/android.json` and `src/notices/notices.json` together.
