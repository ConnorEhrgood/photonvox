# The code inside what the app ships, and its license texts (notices/upstream)

`scripts/make-notices.mjs` writes the app's open-source notices from what ships: the npm packages of the JavaScript bundle, the Maven
modules of the release builds (`notices/android.json`) and the icons. Some of what ships holds other projects' code that no package
metadata names: WebRTC's library holds BoringSSL, Opus and more; React Native's libraries hold folly and boost; Hermes holds JavaScript
of npm packages compiled into it; a few JavaScript and Java files are copies of other authors' code. This folder names that code, with
each project's own license text.

- `manifest.json` says, per library and per file, which projects are inside, with their license id, the texts below and, in
  `sources`, where each text came from: the URL, the tag or commit, the sha256 and the day it was fetched. `hosts` holds the version
  of each library the manifest was made for; `libs` names the component of every `.so` either release carries (the release with
  push has one more than the one without: `libdatastore_shared_counter.so`, from androidx.datastore). `js`, `androidSources` and
  `vendored` name the bundle's files, the Android and native source files and the vendored folders that carry another author's
  notice, with the lines it was made for (`notices`). `apkFiles` ties every file of the APK to a component, or marks it as ours.
  `gaps` lists what the page's sentence is not yet true for (below). A key the script does not know is an error (the documentation
  keys `evidence`, `refNote`, `confidence` and `note` are known and not checked).
- Each folder holds one project's texts, exactly as fetched (or, where `url` starts with `local:`, as copied from a file on this
  machine that is named there).
- `make-notices.mjs` reads only these files: it never goes to the network, and `--check` needs none. It fails (and so do the tests and
  `build-release-apk.sh`) when a text no longer has the sha256 the manifest records, when a release has a `.so` the manifest does not
  account for (or gives to a component that does not carry it), when a library's version is not the one the manifest was made for (each
  version, where the two releases carry two), when a bundled file or an Android source file carries another author's notice, or
  credits code from elsewhere ("borrows heavily from", "based on ... by", "posted at", a Stack Overflow or gist link), that the
  manifest does not name, and when the APK holds a file no `apkFiles` row accounts for (fonts, sounds, license files, native libraries,
  res/raw and assets each need a row of their own; a path with `..` is refused). Code (the dex files) is checked through Gradle's classpath, in
  `notices/android.json`, not through the APK's file names: the `classes*.dex` row only says the dex files are the listed modules'.
- The Android scan reads, in each autolinked package, each library the app builds, React Native's own sources that build the prebuilt
  react-android module (`ReactCommon`, `ReactAndroid/src/main`) and `android/app/src`, the Java, Kotlin, AIDL, C, C++, assembly,
  Objective-C and XML files and every res/raw file, skipping only a Gradle project's build outputs, nested node_modules, tests and
  other platforms' folders, and at a package's root its examples. The other prebuilt modules (Hermes, fbjni, Fresco, WebRTC, AndroidX,
  Google's) have no sources on this machine: what is inside them comes from their libraries and the projects' own files (above). A
  flagged line that is no copy (a pointer to the project's own file, or words that only look like a credit) is recorded as `notCopied`
  with why; never where the line names another holder, a license or a Stack Overflow answer. It does not read: display strings in values XML, a comment that starts after code
  on its line, a comment nested in a Kotlin comment. A package's own copyright is one that names its holder right after the mark and
  the years.

## The page's sentence, and what refuses a release (`--release`)

The page says: "This app includes open-source software. Each component is listed with its license." Where that is not yet true, the
manifest says so in a **gap group**: `{ "id", "what", "why", "close", "members" }`. An entry joins its group with `"gap"`; a
Maven module the manifest has no entry for joins with the group's `members` (`"maven:<id>"`). Every `open` item (no license text could
be had) must be in a group, and so must every module whose only text is its POM's license name and address.

`build-release-apk.sh` runs `make-notices.mjs --check --android --release --apk <the release APK>`. It refuses the release:
- while a group is neither closed (its entries no longer marked) nor accepted, printing one line per group: what it is, why it is not
  yet true, what would close it;
- for a POM-only module no group holds;
- when the list inside the APK is not the one this tree makes: `src/notices/notices.json` ends with a digest of itself, and the APK's
  JavaScript bundle (Hermes bytecode keeps string literals) must hold the digest this tree makes.

A group is **accepted** with a plain mark in the group: `"accepted": true` and `"covers"`, the group's digest when it was accepted
(`make-notices.mjs` `groupDigest`: its id, what, why, close and members, and every component in it with everything the page shows of it,
its texts by their words (a standard text in `notices/licenses` too), its manifest entry's file and notice lines, every file named "the
same as" it (`sameAs`), and the APK files an `apkFiles` row ties to it), plus `"under": "policy"` where the listing policy below applies.
No other field. A change to any of what the digest covers makes it differ from `covers`, and `--check` fails. A file is "the same as"
another only if each of its notice lines is one of that file's lines or a copyright line of a holder they name; the manifest has one
entry for each file, folder, embedded component and replaced module; and `notShipped` is refused on a line that names another holder's
copyright or a Stack Overflow answer.

**The listing policy.** A small imperfection in how an item under a permissive license is listed (a license text from a nearby version
instead of the exact one, a missing copyright line, one shared header standing for several packages' own files) is accepted: its group
is marked `"under": "policy"`, and the script lets such a group hold only components whose license is known and on its permissive list.
An item with no known license, or under a license with real duties (one that would oblige us to publish our own code, such as the GPL,
LGPL or AGPL, or one that forbids commercial use), needs the owner's decision before its group is marked accepted. Decisions are not
recorded in this repository.

**The pin.** The digest alone does not stop a group from being marked accepted by anyone. So `make-notices.mjs` itself pins each
accepted group's id, `covers`, whether it is under the policy, and its exact member list (`PINNED_ACCEPTED`), and the set of open groups
(`PINNED_OPEN`), and `__tests__/notices.test.tsx` holds the same. `--check` and `--release` refuse when the manifest's accepted groups,
their covers, policy marks or members, or its open groups differ from the pin. So widening an accepted group, sheltering an open item
under it, deleting an open group or accepting a new one each need a change to the pin, in a commit a reviewer reads. The pin changes
only when a group is accepted or closed for real (its text is now right), in a commit whose message says which group changed; or when
the digest is made stricter, with every group's members unchanged, in a commit that says so; never to make a release pass. **The script
cannot tell who marked a group or the pin**: the review of every change to the manifest, the pin and the test is what holds them.
`build-release-apk.sh` needs no jest for this: the pin is in the script it runs. **An acceptance does not make the sentence true**: the
page still shows those items as they are (a license name and address, "NOT FOUND", a text without a copyright line), and the page is
shipped as it is.

The digest of the list inside the APK shows the APK was made from a tree whose list had that digest. It is no seal against a list edited
by hand with the digest kept; such an edit is caught where a release is built, because `--check` compares the committed `notices.json`
with what the script writes.

## When a library changes version (or a new one ships): do it again

1. **Find what is inside**, from evidence, not memory: `llvm-strings` (the NDK has it) on each `.so` of the APK's `lib/<abi>/`,
   looking for project paths (`third_party/<name>`), version banners (`WebM Project VP9 Encoder v1.17.0`), function and symbol names,
   tables of constants and copyright lines; the AAR's own entries; the version pins of the host (React Native's
   `gradle/libs.versions.toml`, Hermes' tag in `node_modules/react-native/sdks/.hermesv1version`).
   - **JavaScript compiled into a native library**: Hermes carries JavaScript of npm packages in its bytecode string table. Take the
     long, sentence-like strings of `libhermesvm.so` (`llvm-strings -a -n 25`) and search for each, as a fixed string, in
     `node_modules/**/*.js`: a hit names the package (es-shims' "invalid intrinsic syntax, expected opening `%`" is get-intrinsic).
   - For JavaScript and Android sources, `make-notices.mjs` names every file with a comment that credits another author. Check the
     release with push too: its modules can bring a `.so` of their own (`notices/android.json` `libs.push`).
2. **Fetch each project's license text files only** (LICENSE, COPYING, NOTICE, PATENTS, AUTHORS, a project's own list of third-party
   licenses), one file per `curl`, from the project's own site or official source host, at the version that ships:
   - GitHub: `https://raw.githubusercontent.com/<org>/<repo>/<tag>/<path>`
   - googlesource (WebRTC, Chromium, BoringSSL, libvpx, libaom, libyuv, the Android toolchain's LLVM):
     `https://<host>.googlesource.com/<repo>/+/<ref>/<path>?format=TEXT` answers base64: decode it (`base64 -d`).
   - No code, build files, archives, binaries or package installs, except a few source files on Hermes' and WebRTC's own sites at the
     shipped version: the dtoa header, the files that pin the JavaScript built into Hermes,
     and WebRTC's DEPS, to learn the versions; each logged with why. A notice that exists only inside an archive stays open.
   - `llvm-ryu/ryu.h-header.txt` is the header of a source file on LLVM's site, the one excerpt from outside those two sites.
3. **Record each file** in `sources` (URL, tag or commit, sha256 of the file as committed, the day), and the project in `embedded`
   (name, version, what it is part of, the library, the license id the text states, the files; `refNote` when the ref is not exactly
   the shipped version, and why, and a `gap` while it is not). Set `hosts` to the new versions.
4. Run `node scripts/make-notices.mjs --android` (it asks Gradle and reads the debug APK), then `npm test`, and commit the texts, the
   manifest, `notices/android.json` and `src/notices/notices.json` together.
