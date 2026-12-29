const path = require('path');

module.exports = {
  preset: '@react-native/jest-preset',
  setupFilesAfterEnv: [path.resolve(__dirname, 'jest.setup.js')],
  // @photonvox/calling's core, from source, as Metro and tsconfig paths see it. Nothing from its /web entry.
  moduleNameMapper: {
    '^@photonvox/calling$': path.resolve(__dirname, '../../packages/calling/src/core/index.ts'),
  },
  // Babel's helpers (@babel/runtime) are required from the calling sources, which live outside this folder: look in ours.
  modulePaths: [path.resolve(__dirname, 'node_modules')],
  // Helpers in __tests__/helpers are not tests.
  testMatch: ['**/__tests__/**/*.test.[jt]s?(x)'],
  testPathIgnorePatterns: ['/node_modules/', '/android/', '<rootDir>/preview/'],
  // preview/ is the browser look at the screens: its own package with its own node_modules. Jest neither runs nor maps anything in it.
  modulePathIgnorePatterns: ['<rootDir>/preview/'],
  // The first test of a file also compiles what it imports; on a busy machine or a fresh checkout that alone can take longer than Jest's 5 seconds.
  testTimeout: 30000,
};
