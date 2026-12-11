// Spike A0 (docs/SPIKES.md §2): a headless Chromium softphone on FreeSWITCH's WSS binding, with a fake microphone (Chromium's beep).
// Not product code: the app never speaks SIP (ARCHITECTURE §18a); this only proves FreeSWITCH's side of WebRTC media.
//
//   node call.mjs out <ext> <target> <seconds>    register <ext>, call <target>, hold the call, print stats
//   node call.mjs in <ext> <seconds>              register <ext>, answer the first incoming call, hold it, print stats
//
// Passwords come from ~/.config/photonvox/spike-webrtc.env (SPIKE_<ext>_PASSWORD) and are never printed.
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)('playwright-core'); // same version as web/ (its browsers are in ~/.cache/ms-playwright)
const here = dirname(fileURLToPath(import.meta.url));
const env = Object.fromEntries(readFileSync(join(homedir(), '.config/photonvox/spike-webrtc.env'), 'utf8')
  .split('\n').filter(Boolean).map((l) => l.split('=')));
const [mode, ext, a, b] = process.argv.slice(2);
const target = mode === 'out' ? a : null;
const seconds = Number(mode === 'out' ? b : a) || 10;
const WSS = process.env.SPIKE_WSS || 'wss://10.10.0.60:7443';
const DOMAIN = process.env.SPIKE_DOMAIN || 'spike.vox.test';
const ICE = process.env.SPIKE_ICE ? JSON.parse(process.env.SPIKE_ICE) : [];
const POLICY = process.env.SPIKE_ICE_POLICY || 'all';

const browser = await chromium.launch({
  executablePath: process.env.SPIKE_CHROME || undefined,
  args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', '--ignore-certificate-errors',
    `--use-file-for-fake-audio-capture=${join(dirname(fileURLToPath(import.meta.url)), 'tone.wav')}`,
    // the spike's page is a made-up public origin and staging is a private address: Chrome's Local Network Access check would block it
    '--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights,WebRtcHideLocalIpsWithMdns'],
});
const ctx = await browser.newContext({ ignoreHTTPSErrors: true, permissions: ['microphone'] });
await ctx.route('https://spike.local/**', (r) => r.fulfill({ contentType: 'text/html', body: '<!doctype html><title>spike</title>' }));
const page = await ctx.newPage();
page.on('console', (m) => { if (m.type() === 'error' || process.env.SPIKE_DEBUG) console.error('[page]', m.text().slice(0, 400)); });
await page.goto('https://spike.local/');
await page.addScriptTag({ path: join(here, 'jssip.bundle.js') });

const result = await page.evaluate(async ({ mode, ext, target, seconds, WSS, DOMAIN, pw, ICE, POLICY, DEBUG, DELAY }) => {
  const t0 = performance.now();
  const ms = () => Math.round(performance.now() - t0);
  const events = [];
  const log = (e) => { events.push(`${ms()}ms ${e}`); console.log(`${ms()}ms ${e}`); };
  if (DEBUG) JsSIP.debug.enable('JsSIP:*');
  const ua = new JsSIP.UA({
    sockets: [new JsSIP.WebSocketInterface(WSS)], uri: `sip:${ext}@${DOMAIN}`, authorization_user: ext, password: pw,
    register: true, session_timers: false, user_agent: 'PhotonVox-spike-A0',
  });
  const pcConfig = { iceServers: ICE, iceTransportPolicy: POLICY };
  const registered = new Promise((res, rej) => { ua.on('registered', res); ua.on('registrationFailed', (e) => rej(new Error('registration failed: ' + e.cause))); });
  ua.start();
  await registered; log('registered');

  const session = await new Promise((res, rej) => {
    if (mode === 'out') {
      res(ua.call(`sip:${target}@${DOMAIN}`, { mediaConstraints: { audio: true, video: false }, pcConfig }));
    } else {
      setTimeout(() => rej(new Error('no incoming call')), 60000);
      ua.on('newRTCSession', ({ session, originator }) => {
        if (originator !== 'remote') return;
        log('incoming INVITE');
        // SPIKE_ANSWER_DELAY_MS: a desk phone that rings a while before it is picked up (the ring-together test, §2b)
        session.on('failed', (e) => { log('failed before answer: ' + e.cause); rej(new Error('cancelled: ' + e.cause)); });
        setTimeout(() => { if (session.isEnded()) return; session.answer({ mediaConstraints: { audio: true, video: false }, pcConfig }); res(session); }, DELAY);
      });
    }
  });
  const ended = new Promise((res) => { session.on('ended', (e) => res('ended: ' + e.cause)); session.on('failed', (e) => res('failed: ' + e.cause)); });
  session.on('progress', () => log('progress'));
  session.on('confirmed', () => log('confirmed'));
  const up = await Promise.race([new Promise((res) => session.on('confirmed', () => res(true))), ended]);
  if (up !== true) { ua.stop(); return { events, error: up }; }
  const pc = session.connection;
  pc.addEventListener('iceconnectionstatechange', () => log('ice ' + pc.iceConnectionState));
  // headless Chromium has no audio output, so inbound-rtp audioLevel stays 0: measure the decoded remote audio with WebAudio instead
  const remote = new MediaStream(pc.getReceivers().map((r) => r.track));
  const el = new Audio(); el.srcObject = remote; el.muted = true; el.play().catch(() => {});
  const ac = new AudioContext(); const an = ac.createAnalyser(); an.fftSize = 2048;
  ac.createMediaStreamSource(remote).connect(an);
  const buf = new Float32Array(an.fftSize);
  const peaks = [];
  const tick = setInterval(() => { an.getFloatTimeDomainData(buf); let m = 0; for (const v of buf) m = Math.max(m, Math.abs(v)); peaks.push(m); }, 100);
  for (let i = 0; i < seconds * 2; i++) {
    await new Promise((r) => setTimeout(r, 500));
  }
  const stats = await pc.getStats();
  const by = {}; stats.forEach((r) => { by[r.id] = r; });
  const out = {};
  stats.forEach((r) => {
    if (r.type === 'inbound-rtp' && r.kind === 'audio') out.inbound = { codec: by[r.codecId]?.mimeType, clockRate: by[r.codecId]?.clockRate, packetsReceived: r.packetsReceived, packetsLost: r.packetsLost, jitter: r.jitter, bytesReceived: r.bytesReceived };
    if (r.type === 'outbound-rtp' && r.kind === 'audio') out.outbound = { codec: by[r.codecId]?.mimeType, packetsSent: r.packetsSent, bytesSent: r.bytesSent };
    if (r.type === 'remote-inbound-rtp' && r.kind === 'audio') out.remote = { roundTripTime: r.roundTripTime, packetsLost: r.packetsLost, jitter: r.jitter };
    if (r.type === 'candidate-pair' && r.nominated && r.state === 'succeeded') {
      out.pair = { local: by[r.localCandidateId]?.candidateType + '/' + by[r.localCandidateId]?.protocol + (by[r.localCandidateId]?.relayProtocol ? ' relay over ' + by[r.localCandidateId].relayProtocol : ''), remote: by[r.remoteCandidateId]?.candidateType + '/' + by[r.remoteCandidateId]?.protocol, rtt: r.currentRoundTripTime };
    }
    if (r.type === 'transport') out.dtls = { state: r.dtlsState, srtp: r.srtpCipher, tls: r.tlsVersion };
  });
  clearInterval(tick);
  out.remotePeak = { max: Math.max(...peaks), share_audible: peaks.filter((v) => v > 0.01).length / Math.max(peaks.length, 1) };
  if (mode === 'out') session.terminate();
  out.end = await Promise.race([ended, new Promise((r) => setTimeout(() => r('still up'), 3000))]);
  ua.stop();
  return { events, stats: out };
}, { mode, ext, target, seconds, WSS, DOMAIN, pw: env[`SPIKE_${ext}_PASSWORD`], ICE, POLICY, DEBUG: !!process.env.SPIKE_DEBUG, DELAY: Number(process.env.SPIKE_ANSWER_DELAY_MS || 0) });

console.log(JSON.stringify(result, null, 2));
await browser.close();
