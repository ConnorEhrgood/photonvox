// react-native-safe-area-context's own jest mock: its provider renders its children at once with the metrics a test passes
// (`initialMetrics`), or zero insets. The real provider waits for the native view's first measurement and renders nothing until then.
jest.mock('react-native-safe-area-context', () => require('react-native-safe-area-context/jest/mock').default);
