// Until P10's softphone imports @photonvox/calling for real, this module is the web app's one importer outside the tests. It sits in
// tsconfig.app.json's program (tests do not), so `tsc -p tsconfig.app.json` and the image build resolve both `paths` aliases; a wrong
// alias fails there, not first in P10. P10 may remove it once real code imports the package.
export { VERSION as CALLING_VERSION } from '@photonvox/calling'
export { VERSION as CALLING_WEB_VERSION } from '@photonvox/calling/web'
