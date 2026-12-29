const path = require('path');
const { getDefaultConfig, mergeConfig } = require('@react-native/metro-config');

// @photonvox/calling is read from source (docs/A1-PLAN.md §11): its core has no runtime dependencies, no DOM and no Node, so Metro bundles
// it as is. Only the core entry is aliased; '@photonvox/calling/web' (WebCrypto, IndexedDB, RTCPeerConnection) is deliberately NOT, so
// importing it is a bundling error rather than a crash on the phone.
const callingSrc = path.resolve(__dirname, '../../packages/calling/src');

// preview/ is the browser look at the screens (docs/A3-ANDROID.md, "The look"): its own package with its own React. Never part of the app's bundle.
const defaults = getDefaultConfig(__dirname);
const preview = new RegExp(`^${path.resolve(__dirname, 'preview').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}/.*$`);

/**
 * Metro configuration
 * https://reactnative.dev/docs/metro
 *
 * @type {import('@react-native/metro-config').MetroConfig}
 */
const config = {
  watchFolders: [callingSrc],
  resolver: {
    blockList: [].concat(defaults.resolver.blockList ?? [], preview),
    // The calling sources sit outside this folder: Babel's helpers (@babel/runtime) are resolved from here.
    nodeModulesPaths: [path.resolve(__dirname, 'node_modules')],
    resolveRequest: (context, moduleName, platform) => {
      if (moduleName === '@photonvox/calling') {
        return { type: 'sourceFile', filePath: path.join(callingSrc, 'core/index.ts') };
      }
      return context.resolveRequest(context, moduleName, platform);
    },
  },
};

module.exports = mergeConfig(defaults, config);
