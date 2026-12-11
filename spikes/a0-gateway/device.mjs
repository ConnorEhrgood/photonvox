// Spike A0 (docs/SPIKES.md §2b): the "device" for the gateway prototype: a headless Chromium with a plain RTCPeerConnection and no SIP,
// talking to the gateway's JSON WebSocket. Measures what the user would hear (the decoded remote audio) as call.mjs does.
//   node device.mjs in <seconds> [answer delay ms]      answer the first incoming call after the delay, hold it, report
//   node device.mjs out <target> <seconds>              place a call, hold it, report
// Uses spikes/a0-webrtc's playwright-core and tone.wav.
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const webrtc = join(here, '../a0-webrtc');
const { chromium } = createRequire(join(webrtc, 'package.json'))('playwright-core');
const [mode, a, b, c] = process.argv.slice(2);
const seconds = Number(mode === 'out' ? b : a) || 10;
const delay = Number(mode === 'in' ? b : 0) || 0;
const target = mode === 'out' ? a : null;
const GW = process.env.SPIKE_GW || 'http://127.0.0.1:8099';

const browser = await chromium.launch({
  executablePath: process.env.SPIKE_CHROME || undefined,
  args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${join(webrtc, 'tone.wav')}`,
    '--disable-features=WebRtcHideLocalIpsWithMdns'],
});
const page = await (await browser.newContext({ permissions: ['microphone'] })).newPage();
page.on('console', (m) => { if (m.type() === 'error' || process.env.SPIKE_DEBUG) console.error('[page]', m.text()); });
await page.goto(GW + '/');

const result = await page.evaluate(async ({ mode, target, seconds, delay, GW }) => {
  const t0 = performance.now();
  const ms = () => Math.round(performance.now() - t0);
  const events = [];
  const log = (e) => events.push(`${ms()}ms ${e}`);
  const ws = new WebSocket(GW.replace('http', 'ws') + '/device');
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('device socket')); });
  log('connected to the gateway');
  const inbox = [];
  let wake = null;
  ws.onmessage = (e) => { inbox.push(JSON.parse(e.data)); if (wake) wake(); };
  const next = async (types, timeout = 60000) => {
    const end = performance.now() + timeout;
    for (;;) {
      const i = inbox.findIndex((m) => types.includes(m.type));
      if (i >= 0) return inbox.splice(i, 1)[0];
      if (performance.now() > end) return { type: 'timeout' };
      await new Promise((r) => { wake = r; setTimeout(r, 200); });
    }
  };
  const send = (m) => ws.send(JSON.stringify(m));
  const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
  const pc = new RTCPeerConnection({ iceServers: [] });
  mic.getTracks().forEach((t) => pc.addTrack(t, mic));
  pc.addEventListener('iceconnectionstatechange', () => log('ice ' + pc.iceConnectionState));
  const gathered = () => new Promise((r) => { if (pc.iceGatheringState === 'complete') r(); pc.addEventListener('icegatheringstatechange', () => pc.iceGatheringState === 'complete' && r()); });

  let id;
  if (mode === 'in') {
    const offer = await next(['offer']);
    if (offer.type !== 'offer') return { events, error: 'no offer' };
    id = offer.id;
    log(`offer from ${offer.from} (DTLS ${/a=fingerprint/.test(offer.sdp)}, ICE ${/a=ice-ufrag/.test(offer.sdp)}, opus ${/opus/i.test(offer.sdp)})`);
    await pc.setRemoteDescription({ type: 'offer', sdp: offer.sdp });
    if (delay) {
      const cancelled = await next(['cancel'], delay);
      if (cancelled.type === 'cancel') { log('cancelled while ringing (another registration answered)'); ws.close(); return { events, cancelled: true }; }
    }
    await pc.setLocalDescription(await pc.createAnswer());
    await gathered();
    send({ type: 'answer', id, sdp: pc.localDescription.sdp });
    log('answered');
  } else {
    await pc.setLocalDescription(await pc.createOffer());
    await gathered();
    send({ type: 'call', to: target, sdp: pc.localDescription.sdp });
    const ans = await next(['answered', 'bye'], 30000);
    if (ans.type !== 'answered') return { events, error: 'not answered: ' + ans.type };
    id = ans.id;
    await pc.setRemoteDescription({ type: 'answer', sdp: ans.sdp });
    log('answered by ' + target);
  }

  const remote = new MediaStream(pc.getReceivers().map((r) => r.track));
  const el = new Audio(); el.srcObject = remote; el.muted = true; el.play().catch(() => {});
  const ac = new AudioContext(); const an = ac.createAnalyser(); an.fftSize = 2048;
  ac.createMediaStreamSource(remote).connect(an);
  const buf = new Float32Array(an.fftSize); const peaks = [];
  const tick = setInterval(() => { an.getFloatTimeDomainData(buf); let m = 0; for (const v of buf) m = Math.max(m, Math.abs(v)); peaks.push(m); }, 100);
  const bye = await next(['bye'], seconds * 1000);
  clearInterval(tick);
  if (bye.type === 'bye') log('bye from the far end'); else { send({ type: 'bye', id }); log('hung up'); }
  const stats = {}; const by = {};
  (await pc.getStats()).forEach((r) => { by[r.id] = r; });
  Object.values(by).forEach((r) => {
    if (r.type === 'inbound-rtp' && r.kind === 'audio') stats.inbound = { codec: by[r.codecId]?.mimeType, packetsReceived: r.packetsReceived, packetsLost: r.packetsLost };
    if (r.type === 'transport') stats.dtls = r.dtlsState + ' ' + r.srtpCipher;
  });
  stats.remotePeak = { max: Math.max(0, ...peaks), share_audible: peaks.filter((v) => v > 0.01).length / Math.max(peaks.length, 1) };
  pc.close(); ws.close();
  return { events, stats };
}, { mode, target, seconds, delay, GW });

console.log(JSON.stringify(result, null, 2));
await browser.close();
