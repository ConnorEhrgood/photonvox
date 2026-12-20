/**
 * @format
 */

import { AppRegistry } from 'react-native';
import App from './App';
import { name as appName } from './app.json';
import { registerIncomingCallTask } from './src/calling/incomingCall';

AppRegistry.registerComponent(appName, () => App);
// A pushed call with the app killed: the native side reports it to Telecom, then runs this task so the engine connects and claims the call.
registerIncomingCallTask(AppRegistry);
