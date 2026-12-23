package sdp

import (
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// The descriptions in testdata: chrome-*.sdp are what Chromium (headless shell 1248) made on 2026-12-22 with @photonvox/calling's settings
// (bundlePolicy balanced, rtcpMuxPolicy require), its addresses replaced by documentation ones; firefox-*.sdp are what Firefox 142 made on
// 2026-12-23 with the same (its addresses are its own random .local names). Two peers of each talked to each other through Clean: connected,
// with sound, held. *-answer-engine.sdp are the answers of Chromium (headless shell 1248) and Firefox 159 to FreeSWITCH 1.11.5's own offer, as
// staging's engine got them on 2026-12-23 (addresses and ICE names replaced): FreeSWITCH offers RTP/SAVPF, and an answer repeats it. webkit-* are the
// same from WebKit 27.2 (Playwright's build for Linux: Safari's engine and WebRTC library, not Safari itself), 2026-12-23. safari and android are written after that browser's and react-native-webrtc's form, not captured.
func read(t testing.TB, name string) string {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("testdata", name+".sdp"))
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func lines(s string) []string { return strings.Split(strings.TrimSuffix(s, "\r\n"), "\r\n") }

// left are the lines of a real description that are left out on purpose: what FreeSWITCH has no use for.
func left(l string) bool {
	return l == "a=extmap-allow-mixed" || strings.HasPrefix(l, "a=rtcp-xr:") || strings.HasPrefix(l, "a=rtcp:") && strings.HasSuffix(l, ".local") || strings.Contains(l, " tcp ") || strings.Contains(l, " TCP ") ||
		strings.Contains(l, " ISAC/")
}

// A real app's description keeps everything FreeSWITCH reads, for each browser and platform.
func TestRealDescriptionsPass(t *testing.T) {
	files, err := filepath.Glob("testdata/*.sdp")
	if err != nil || len(files) != 14 {
		t.Fatalf("%d descriptions, %v", len(files), err)
	}
	for _, f := range files {
		name := strings.TrimSuffix(filepath.Base(f), ".sdp")
		t.Run(name, func(t *testing.T) {
			in := read(t, name)
			out, err := Clean(in)
			if err != nil {
				t.Fatalf("refused: %v", err)
			}
			got := lines(out)
			for _, l := range lines(in) {
				want := l
				switch {
				case left(l):
					continue
				case l == "a=sendrecv" && (strings.Contains(in, "\r\na=sendonly\r\n") || strings.Contains(in, "\r\na=recvonly\r\n")):
					continue // Firefox says it for the session, and the audio line's own direction counts
				case strings.HasPrefix(l, "a=candidate:"):
					want, _, _ = strings.Cut(strings.Replace(l, " UDP ", " udp ", 1), " generation ")
					if !slices.ContainsFunc(got, func(g string) bool { return g == want || strings.HasPrefix(g, want+" generation ") }) {
						t.Errorf("lost: %s", l)
					}
					continue
				case strings.HasPrefix(l, "m=audio ") && name == "safari-offer":
					want = strings.Replace(l, " 103 ", " ", 1) // iSAC, which FreeSWITCH does not have
				}
				if !slices.Contains(got, want) {
					t.Errorf("lost: %s", l)
				}
			}
			if again, err := Clean(out); err != nil || again != out {
				t.Errorf("its own result is not taken again unchanged (%v)", err)
			}
		})
	}
}

// small is the least a description needs.
const small = "v=0\r\no=- 4611731400430051336 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n" +
	"a=rtpmap:111 opus/48000/2\r\na=fingerprint:sha-256 " +
	"00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF\r\n" +
	"a=ice-ufrag:abcd\r\na=ice-pwd:0123456789abcdefghijkl\r\n"

func TestTheLeastDescription(t *testing.T) {
	want := "v=0\r\no=- 4611731400430051336 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 0.0.0.0\r\n" +
		"a=ice-ufrag:abcd\r\na=ice-pwd:0123456789abcdefghijkl\r\na=fingerprint:sha-256 " +
		"00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF\r\n" +
		"a=sendrecv\r\na=rtpmap:111 opus/48000/2\r\n"
	for name, in := range map[string]string{"CRLF": small, "LF": strings.ReplaceAll(small, "\r\n", "\n")} {
		if got, err := Clean(in); err != nil || got != want {
			t.Errorf("%s: %q, %v", name, got, err)
		}
	}
}

// The answer to FreeSWITCH's offer keeps the offer's word for the transport, and the checks that make it an encrypted call hold for it too.
func TestTheEnginesWordForTheTransport(t *testing.T) {
	engine := strings.Replace(small, "UDP/TLS/RTP/SAVPF", "RTP/SAVPF", 1)
	if got, err := Clean(engine); err != nil || !strings.Contains(got, "\r\nm=audio 9 RTP/SAVPF 111\r\n") {
		t.Fatalf("%q, %v", got, err)
	}
	if _, err := Clean(strings.Replace(engine, "a=fingerprint", "a=nofingerprint", 1)); !errors.Is(err, ErrFingerprint) {
		t.Errorf("no fingerprint: %v", err)
	}
	if _, err := Clean(engine + "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:\r\n"); !errors.Is(err, ErrCrypto) {
		t.Errorf("a=crypto: %v", err)
	}
}

func TestRefused(t *testing.T) {
	swap := func(old, new string) string { return strings.Replace(small, old, new, 1) }
	video := "m=video 9 UDP/TLS/RTP/SAVPF 96\r\na=rtpmap:96 VP8/90000\r\n"
	for name, c := range map[string]struct {
		in   string
		want Error
	}{
		"empty":                      {"", ErrForm},
		"not an SDP":                 {"v=0 offer 1", ErrForm},
		"another version":            {swap("v=0", "v=1"), ErrForm},
		"too many lines":             {small + strings.Repeat("a=x\r\n", maxLines), ErrForm},
		"a line too long":            {small + "a=x:" + strings.Repeat("y", maxLine) + "\r\n", ErrForm},
		"no origin":                  {swap("o=- 4611731400430051336 2 IN IP4 127.0.0.1\r\n", ""), ErrOrigin},
		"an origin with a bad field": {swap("4611731400430051336", "46117314004300513%d"), ErrOrigin},
		"two origins":                {swap("s=-", "o=- 1 2 IN IP4 127.0.0.1"), ErrOrigin},
		"no media":                   {"v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n", ErrMedia},
		"video after the audio":      {small + video, ErrMedia},
		"video before the audio":     {swap("m=audio", video+"m=audio"), ErrMedia},
		"video only":                 {swap("m=audio", "m=video"), ErrMedia},
		"two audio lines":            {small + "m=audio 9 UDP/TLS/RTP/SAVPF 0\r\n", ErrMedia},
		"fax":                        {small + "m=image 9 udptl t38\r\n", ErrMedia},
		"data":                       {small + "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n", ErrMedia},
		"no formats":                 {swap("SAVPF 111", "SAVPF"), ErrMedia},
		"too many formats":           {swap("SAVPF 111", "SAVPF"+strings.Repeat(" 111", maxFormats+1)), ErrMedia},
		"a format that is no number": {swap("SAVPF 111", "SAVPF 111 opus"), ErrMedia},
		"a format above 127":         {swap("SAVPF 111", "SAVPF 111 128"), ErrMedia},
		"port 0":                     {swap("audio 9", "audio 0"), ErrMedia},
		"a port above 65535":         {swap("audio 9", "audio 65536"), ErrMedia},
		"a port with a count":        {swap("audio 9", "audio 9/2"), ErrMedia},
		"plain RTP":                  {swap("UDP/TLS/RTP/SAVPF", "RTP/AVP"), ErrTransport},
		"SDES's transport":           {swap("UDP/TLS/RTP/SAVPF", "RTP/SAVP"), ErrTransport},
		"DTLS over TCP":              {swap("UDP/TLS/RTP/SAVPF", "TCP/TLS/RTP/SAVPF"), ErrTransport},
		// GHSA-fvjx-g9x8-3xqh: encrypted audio with an empty key.
		"a=crypto with an empty key":    {small + "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:\r\n", ErrCrypto},
		"a=crypto with a key":           {small + "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:WVNfX19zZW1jdGwgKCkgewkyMjA7fQp9CnVubGVz\r\n", ErrCrypto},
		"a=crypto in the session":       {swap("s=-", "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:"), ErrCrypto},
		"a=Crypto, spelled another way": {small + "a=Crypto:1 AES_CM_128_HMAC_SHA1_80 inline:\r\n", ErrCrypto},
		"a=crypto with a space":         {small + "a= crypto :1 AES_CM_128_HMAC_SHA1_80 inline:\r\n", ErrCrypto},
		"no fingerprint":                {swap("a=fingerprint", "a=nofingerprint"), ErrFingerprint},
		"a fingerprint cut short":       {swap(":EE:FF\r\n", "\r\n"), ErrFingerprint},
		"a fingerprint that is no hex":  {swap("sha-256 00", "sha-256 ZZ"), ErrFingerprint},
		"an old fingerprint":            {swap("sha-256", "md5"), ErrFingerprint},
		"no ICE user name":              {swap("a=ice-ufrag:abcd", "a=ice-ufrag:"), ErrICE},
		"an ICE password too short":     {swap("0123456789abcdefghijkl", "0123456789"), ErrICE},
		"no codec it knows":             {swap("opus/48000/2", "AMR/8000"), ErrCodec},
		"digits only, no voice":         {swap("opus/48000/2", "telephone-event/8000"), ErrCodec},
		"a format with no name":         {swap("a=rtpmap:111 opus/48000/2\r\n", ""), ErrCodec},
	} {
		out, err := Clean(c.in)
		if !errors.Is(err, c.want) || out != "" {
			t.Errorf("%s: %q, %v; want %v", name, out, err, c.want)
		}
		if Reason(err) != string(c.want) || !strings.HasPrefix(err.Error(), "sdp: ") {
			t.Errorf("%s: the reason is %q (%v)", name, Reason(err), err)
		}
	}
	if Reason(errors.New("x")) != "" {
		t.Error("another error has a reason")
	}
}

// A line that is not known, or an optional one that cannot be read, is left out, and the call goes on.
func TestLeftOut(t *testing.T) {
	plain, err := Clean(small)
	if err != nil {
		t.Fatal(err)
	}
	for _, l := range []string{
		"a=new-thing:1", "a=key-mgmt:mikey AQAFgM0XflABAAAAAAAAAAAAAAsAyO", "k=clear:secret", "b=AS:4", "i=x", "nonsense", "=", "a=", "",
		"a=setup:holdconn", "a=setup:%s%s%n", "a=ice-ufrag:x\x00y", "a=sendrecv:1", "a=sendonly2", "c=IN IP4 evil.example", "c=IN IP4 a b",
		"a=ptime:0", "a=maxptime:99999", "a=rtcp-mux:1", "a=mid:" + strings.Repeat("m", 17), "a=ssrc:12345678901 cname:x", "a=ssrc:1 fmtp:x",
		"a=extmap:1 with space here", "a=group:LS 0", "a=rtcp-fb:* nack", "a=rtcp-fb:96 nack", "a=fmtp:96 a=b", "a=fmtp:111 \"quoted\"",
		"a=fmtp:111 " + strings.Repeat("x", 257), "a=rtpmap:111 PCMU/8000", "a=rtpmap:96 VP8/90000", "a=rtpmap:x", "a=fingerprint:sha-256 AA",
		"a=fingerprint:sha-256 " + strings.TrimSuffix(strings.Repeat("AA:", 32), ":"), // a second one: the first counts
		"a=candidate:1 1 tcp 1518280447 192.0.2.31 9 typ host tcptype active", "a=candidate:1 1 udp 1 192.0.2.31 9", "a=candidate:",
		"a=candidate:1 3 udp 1 192.0.2.31 9 typ host", "a=candidate:1 1 udp -1 192.0.2.31 9 typ host", "a=candidate:1 1 udp 1 host.example 9 typ host",
		"a=candidate:1 1 udp 1 192.0.2.31 70000 typ host", "a=candidate:1 1 udp 1 192.0.2.31 9 kind host", "a=candidate:1 1 udp 1 192.0.2.31 9 typ any",
		"a=candidate:%n 1 udp 1 192.0.2.31 9 typ host", "a=candidate:1 1 udp 1 fe80::1%eth0 9 typ host",
	} {
		if got, err := Clean(small + l + "\r\n"); err != nil || got != plain {
			t.Errorf("%q: %q, %v", l, got, err)
		}
	}
}

func TestWhatGoesOn(t *testing.T) {
	for l, want := range map[string]string{
		"c=IN IP6 2001:db8::1": "c=IN IP6 2001:db8::1", "a=recvonly": "a=recvonly", "a=setup:passive": "a=setup:passive", "a=ptime:20": "a=ptime:20",
		"a=candidate:1 2 UDP 5 2001:db8::1 9 typ relay raddr 192.0.2.1 rport 0": "a=candidate:1 2 udp 5 2001:db8::1 9 typ relay raddr 192.0.2.1 rport 0",
		"a=candidate:1 1 udp 5 192.0.2.1 9 typ prflx raddr x rport 0":           "a=candidate:1 1 udp 5 192.0.2.1 9 typ prflx",
		"a=candidate:1 1 udp 5 192.0.2.1 9 typ host ufrag x generation 2 y z":   "a=candidate:1 1 udp 5 192.0.2.1 9 typ host generation 2",
		"a=candidate:1 1 udp 5 192.0.2.1 9 typ host generation x":               "a=candidate:1 1 udp 5 192.0.2.1 9 typ host",
		"a=rtcp-fb:111 transport-cc":                                            "a=rtcp-fb:111 transport-cc", "a=fmtp:111 useinbandfec=1": "a=fmtp:111 useinbandfec=1",
	} {
		got, err := Clean(small + l + "\r\n")
		if err != nil || !slices.Contains(lines(got), want) {
			t.Errorf("%q: %q, %v", l, got, err)
		}
	}
	// A format without a name FreeSWITCH knows goes from the m= line with its other lines; the same format twice is named once.
	got, err := Clean(strings.Replace(small, "SAVPF 111", "SAVPF 96 0 111 111 13", 1) + "a=rtpmap:96 AMR/8000\r\na=fmtp:96 octet-align=1\r\n")
	if err != nil || !strings.Contains(got, "SAVPF 0 111 13\r\n") || strings.Contains(got, "96") {
		t.Errorf("the formats: %q, %v", got, err)
	}
	many := strings.Repeat("a=candidate:1 1 udp 5 192.0.2.1 9 typ host\r\n", maxCandidates+5)
	if got, err := Clean(small + many); err != nil || strings.Count(got, "a=candidate:") != maxCandidates {
		t.Errorf("too many candidates: %d, %v", strings.Count(got, "a=candidate:"), err)
	}
}

// Whatever comes in, what goes out is one encrypted audio line of printable text that Clean takes again unchanged.
func FuzzClean(f *testing.F) {
	files, _ := filepath.Glob("testdata/*.sdp")
	for _, name := range files {
		f.Add(read(f, strings.TrimSuffix(filepath.Base(name), ".sdp")))
	}
	f.Add(small)
	f.Add(small + "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:\r\n")
	f.Fuzz(func(t *testing.T, in string) {
		out, err := Clean(in)
		if err != nil {
			return
		}
		if strings.Count(out, "\r\nm=") != 1 || !strings.Contains(out, "\r\nm=audio ") || !strings.Contains(out, "RTP/SAVPF ") ||
			strings.Contains(strings.ToLower(out), "a=crypto") {
			t.Fatalf("%q", out)
		}
		for _, r := range strings.ReplaceAll(out, "\r\n", "") {
			if r < ' ' || r > '~' {
				t.Fatalf("%q in %q", r, out)
			}
		}
		if again, err := Clean(out); err != nil || again != out {
			t.Fatalf("not stable: %q then %q, %v", out, again, err)
		}
	})
}
