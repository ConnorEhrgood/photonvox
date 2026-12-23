// Package sdp checks and rebuilds the audio description an app device sends (VOX-B-7, December audit 2026-12-22). FreeSWITCH parses that
// text in C, for every organization on the engine at once, and versions before 1.11.2 crash on some descriptions (a=crypto with an empty
// key, a video line). So nothing of the device's text goes to FreeSWITCH as it came: Clean reads it, refuses what is not one encrypted
// audio line, and writes a new description from the parts it knows, each checked. It stays after FreeSWITCH is upgraded: it stops the next
// flaw of this kind too.
//
// What it refuses and what it leaves out differ on purpose. A description our apps never make (a second media line, a=crypto, another
// transport, no fingerprint) is refused. A line it does not know, or an optional one it cannot read, is only left out: a new browser
// version that adds an attribute must not cost anyone a call, an emergency call least of all.
package sdp

import (
	"errors"
	"net/netip"
	"regexp"
	"strconv"
	"strings"
)

// Limits on what is read and written. A real app's description has about 50 lines and at most a few dozen candidates.
const (
	maxLines      = 512
	maxLine       = 1024
	maxFormats    = 32
	maxCandidates = 48 // FreeSWITCH keeps 50 for each component
)

// Error says why a description is refused, in a fixed word that is safe to log: it never holds any of the device's text.
type Error string

func (e Error) Error() string { return "sdp: " + string(e) }

// The refusals.
const (
	ErrForm        = Error("form")        // not an SDP, or too many or too long lines
	ErrOrigin      = Error("origin")      // no o= line that can be read
	ErrMedia       = Error("media")       // not exactly one m=audio line with a port and formats
	ErrTransport   = Error("transport")   // the audio is not over one of transports
	ErrCrypto      = Error("crypto")      // a=crypto (keys in the description, which our apps never use)
	ErrFingerprint = Error("fingerprint") // no DTLS fingerprint that can be read
	ErrICE         = Error("ice")         // no ICE user name and password that can be read
	ErrCodec       = Error("codec")       // no audio codec the phone system knows
)

// transports are the two names of the one transport our apps use, DTLS-SRTP. An app's own offer says UDP/TLS/RTP/SAVPF. FreeSWITCH's offer says
// RTP/SAVPF, with a fingerprint, and an app's answer repeats the offer's word (RFC 8829, 5.3.1). With the first one alone every answer to an incoming
// call was refused (staging, 2026-12-23). The description that goes on names the one the device gave. A fingerprint is asked for either way.
var transports = map[string]bool{"UDP/TLS/RTP/SAVPF": true, "RTP/SAVPF": true}

// Reason is err's fixed word, for the log.
func Reason(err error) string {
	var e Error
	if errors.As(err, &e) {
		return string(e)
	}
	return ""
}

var (
	reOrigin  = regexp.MustCompile(`^([!-~]{1,64}) ([0-9]{1,20}) ([0-9]{1,20}) IN (IP4|IP6) ([0-9A-Fa-f.:]{2,45})$`)
	reConn    = regexp.MustCompile(`^IN (IP4|IP6) ([0-9A-Fa-f.:]{2,45})$`)
	reRtpmap  = regexp.MustCompile(`^([0-9]{1,3}) ([A-Za-z0-9-]{1,32})/([0-9]{4,6})(/[1-9])?$`)
	reFmtp    = regexp.MustCompile(`^([0-9]{1,3}) ([A-Za-z0-9=;:,./ _+-]{1,256})$`)
	reRtcpFb  = regexp.MustCompile(`^([0-9]{1,3}) [a-z0-9 -]{1,64}$`)
	reSetup   = regexp.MustCompile(`^(actpass|active|passive)$`)
	rePrint   = regexp.MustCompile(`^(?:sha-256 [0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){31}|sha-384 [0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){47}|sha-512 [0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){63})$`)
	reUfrag   = regexp.MustCompile(`^[A-Za-z0-9+/]{4,256}$`)
	rePwd     = regexp.MustCompile(`^[A-Za-z0-9+/]{22,256}$`)
	reLocal   = regexp.MustCompile(`^[A-Za-z0-9-]{1,63}\.local$`) // a browser's mDNS name, which hides the computer's own address
	reFound   = regexp.MustCompile(`^[A-Za-z0-9+/]{1,32}$`)
	reDigits  = regexp.MustCompile(`^[0-9]{1,10}$`)
	reType    = regexp.MustCompile(`^(host|srflx|prflx|relay)$`)
	reFormats = regexp.MustCompile(`^[0-9]{1,3}$`)
)

// optional are the attributes that go on when their value has the form given, besides those Clean reads itself. Any other is left out.
var optional = map[string]*regexp.Regexp{
	"ice-options":       regexp.MustCompile(`^[a-z0-9 -]{1,64}$`),
	"group":             regexp.MustCompile(`^BUNDLE( [A-Za-z0-9_-]{1,16}){0,4}$`),
	"msid-semantic":     regexp.MustCompile(`^ ?WMS( [!-~]{1,80}){0,4}$`),
	"mid":               regexp.MustCompile(`^[A-Za-z0-9_-]{1,16}$`),
	"msid":              regexp.MustCompile(`^[!-~]{1,80}( [!-~]{1,80})?$`),
	"ssrc":              regexp.MustCompile(`^[0-9]{1,10} (cname|msid|mslabel|label):[!-~]{1,80}( [!-~]{1,80})?$`),
	"extmap":            regexp.MustCompile(`^[0-9]{1,3}(/(sendrecv|sendonly|recvonly|inactive))? [!-~]{1,120}$`),
	"rtcp":              regexp.MustCompile(`^[0-9]{1,5}( IN (IP4|IP6) [0-9A-Fa-f.:]{2,45})?$`),
	"ptime":             regexp.MustCompile(`^(10|20|30|40|60|80|100|120)$`),
	"maxptime":          regexp.MustCompile(`^(10|20|30|40|60|80|100|120)$`),
	"rtcp-mux":          regexp.MustCompile(`^$`),
	"rtcp-rsize":        regexp.MustCompile(`^$`),
	"end-of-candidates": regexp.MustCompile(`^$`),
}

// repeats are the optional attributes that may come more than once. Of any other only the first goes on.
var repeats = map[string]bool{"ssrc": true, "extmap": true, "msid": true}

// codecs are the audio formats that go on, by name; voice says the format can carry speech by itself (a call needs one that does).
var codecs = map[string]struct{ voice bool }{
	"opus": {true}, "g722": {true}, "pcmu": {true}, "pcma": {true}, "ilbc": {true}, "red": {false}, "cn": {false}, "telephone-event": {false},
}

// static are the formats with a fixed number, which need no a=rtpmap (RFC 3551).
var static = map[string]string{"0": "pcmu", "8": "pcma", "9": "g722", "13": "cn"}

// section is what was read of the session's part (before the m= line) or of the media's.
type section struct {
	conn       string
	rtpmap     map[string]string // format to "name/rate"
	names      map[string]string // format to its codec's name, in lower case
	fmtp       []pair
	fb         []pair
	print      string
	setup      string
	ufrag, pwd string
	direction  string
	candidates []string
	others     []string // whole a= lines, in order
	seen       map[string]bool
}

type pair struct{ pt, value string }

func newSection() *section {
	return &section{rtpmap: map[string]string{}, names: map[string]string{}, seen: map[string]bool{}}
}

// Clean is the device's description rebuilt for FreeSWITCH, or why it is refused (an Error). What it gives is a description it takes
// again unchanged.
func Clean(in string) (string, error) {
	lines := strings.Split(in, "\n")
	if len(lines) > maxLines || strings.TrimSuffix(lines[0], "\r") != "v=0" {
		return "", ErrForm
	}
	session, media := newSection(), (*section)(nil)
	var origin, port, proto string
	var formats []string
	for _, l := range lines[1:] {
		l = strings.TrimSuffix(l, "\r")
		if len(l) > maxLine {
			return "", ErrForm
		}
		kind, value, _ := strings.Cut(l, "=")
		at := session
		if media != nil {
			at = media
		}
		switch kind {
		case "o":
			if origin != "" || media != nil || !reOrigin.MatchString(value) {
				return "", ErrOrigin
			}
			origin = value
		case "m":
			if media != nil {
				return "", ErrMedia
			}
			var err error
			if port, proto, formats, err = audio(value); err != nil {
				return "", err
			}
			media = newSection()
		case "c":
			if m := reConn.FindStringSubmatch(value); m != nil && at.conn == "" {
				at.conn = value
			}
		case "a":
			if err := at.attribute(value); err != nil {
				return "", err
			}
		}
	}
	switch {
	case origin == "":
		return "", ErrOrigin
	case media == nil:
		return "", ErrMedia
	}
	return rebuild(origin, port, proto, formats, session, media)
}

// audio reads the m= line: the audio's port, transport and formats.
func audio(value string) (port, proto string, formats []string, err error) {
	f := strings.Split(value, " ")
	if len(f) < 4 || len(f) > 3+maxFormats || f[0] != "audio" {
		return "", "", nil, ErrMedia
	}
	if !transports[f[2]] {
		return "", "", nil, ErrTransport
	}
	if n, err := strconv.ParseUint(f[1], 10, 16); err != nil || n == 0 {
		return "", "", nil, ErrMedia
	}
	seen := map[string]bool{}
	for _, pt := range f[3:] {
		if n, _ := strconv.Atoi(pt); !reFormats.MatchString(pt) || n > 127 {
			return "", "", nil, ErrMedia
		}
		if !seen[pt] {
			seen[pt], formats = true, append(formats, pt)
		}
	}
	return f[1], f[2], formats, nil
}

// attribute reads one a= line. Only a=crypto is refused here; one that cannot be read is left out.
func (s *section) attribute(line string) error {
	name, value, _ := strings.Cut(line, ":")
	set := func(to *string, re *regexp.Regexp) {
		if *to == "" && re.MatchString(value) {
			*to = value
		}
	}
	switch name {
	case "sendrecv", "sendonly", "recvonly", "inactive":
		if s.direction == "" && value == "" {
			s.direction = name
		}
	case "fingerprint":
		set(&s.print, rePrint)
	case "setup":
		set(&s.setup, reSetup)
	case "ice-ufrag":
		set(&s.ufrag, reUfrag)
	case "ice-pwd":
		set(&s.pwd, rePwd)
	case "rtpmap":
		if m := reRtpmap.FindStringSubmatch(value); m != nil && s.rtpmap[m[1]] == "" {
			s.rtpmap[m[1]], s.names[m[1]] = value, strings.ToLower(m[2])
		}
	case "fmtp":
		if m := reFmtp.FindStringSubmatch(value); m != nil {
			s.fmtp = append(s.fmtp, pair{m[1], value})
		}
	case "rtcp-fb":
		if m := reRtcpFb.FindStringSubmatch(value); m != nil {
			s.fb = append(s.fb, pair{m[1], value})
		}
	case "candidate":
		if c := candidate(value); c != "" && len(s.candidates) < maxCandidates {
			s.candidates = append(s.candidates, c)
		}
	default:
		if strings.EqualFold(strings.TrimSpace(name), "crypto") {
			return ErrCrypto
		}
		if re := optional[name]; re != nil && re.MatchString(value) && (repeats[name] || !s.seen[name]) {
			s.seen[name] = true
			s.others = append(s.others, line)
		}
	}
	return nil
}

// candidate rebuilds one ICE candidate from its fixed fields, its related address and its generation; the other extensions mean nothing to
// FreeSWITCH. One over TCP is left out: FreeSWITCH has no ICE over TCP. "" when it cannot be read.
func candidate(value string) string {
	f := strings.Fields(value)
	if len(f) < 8 || !reFound.MatchString(f[0]) || f[1] != "1" && f[1] != "2" || !strings.EqualFold(f[2], "udp") || !reDigits.MatchString(f[3]) ||
		!address(f[4]) || !portOK(f[5]) || f[6] != "typ" || !reType.MatchString(f[7]) {
		return ""
	}
	out := strings.Join([]string{f[0], f[1], "udp", f[3], f[4], f[5], "typ", f[7]}, " ")
	rest := f[8:]
	if len(rest) >= 4 && rest[0] == "raddr" && address(rest[1]) && rest[2] == "rport" && portOK(rest[3]) {
		out += " raddr " + rest[1] + " rport " + rest[3]
		rest = rest[4:]
	}
	for ; len(rest) >= 2; rest = rest[2:] {
		if rest[0] == "generation" && reDigits.MatchString(rest[1]) {
			return out + " generation " + rest[1]
		}
	}
	return out
}

func address(s string) bool {
	if a, err := netip.ParseAddr(s); err == nil {
		return a.Zone() == ""
	}
	return reLocal.MatchString(s)
}

func portOK(s string) bool {
	_, err := strconv.ParseUint(s, 10, 16)
	return err == nil
}

// rebuild writes the description: the media's own value where there is one, else the session's (Firefox gives its fingerprint there).
func rebuild(origin, port, proto string, formats []string, session, media *section) (string, error) {
	either := func(m, s string) string {
		if m != "" {
			return m
		}
		return s
	}
	print, setup := either(media.print, session.print), either(media.setup, session.setup)
	ufrag, pwd := either(media.ufrag, session.ufrag), either(media.pwd, session.pwd)
	switch {
	case print == "":
		return "", ErrFingerprint
	case ufrag == "" || pwd == "":
		return "", ErrICE
	}
	voice := false
	var pts []string
	for _, pt := range formats {
		name := either(media.names[pt], static[pt])
		if c, ok := codecs[name]; ok {
			voice, pts = voice || c.voice, append(pts, pt)
		}
	}
	if !voice {
		return "", ErrCodec
	}
	var b strings.Builder
	line := func(parts ...string) {
		for _, p := range parts {
			b.WriteString(p)
		}
		b.WriteString("\r\n")
	}
	line("v=0")
	line("o=", origin)
	line("s=-")
	line("t=0 0")
	for _, l := range session.others {
		line("a=", l)
	}
	line("m=audio ", port, " ", proto, " ", strings.Join(pts, " "))
	line("c=", either(either(media.conn, session.conn), "IN IP4 0.0.0.0"))
	for _, c := range media.candidates {
		line("a=candidate:", c)
	}
	line("a=ice-ufrag:", ufrag)
	line("a=ice-pwd:", pwd)
	line("a=fingerprint:", print)
	if setup != "" {
		line("a=setup:", setup)
	}
	line("a=", either(either(media.direction, session.direction), "sendrecv"))
	for _, l := range media.others {
		line("a=", l)
	}
	for _, pt := range pts {
		if m := media.rtpmap[pt]; m != "" {
			line("a=rtpmap:", m)
		}
		for _, p := range media.fb {
			if p.pt == pt {
				line("a=rtcp-fb:", p.value)
			}
		}
		for _, p := range media.fmtp {
			if p.pt == pt {
				line("a=fmtp:", p.value)
			}
		}
	}
	return b.String(), nil
}
