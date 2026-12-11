package protocol

import "strings"

// MaxCallerName is the longest caller name a ring carries, in characters (code points).
const MaxCallerName = 80

// NormalizeCaller turns the caller ID a SIP From header gave (its user part and display name, as received) into the contract's form, so
// that a ring is never refused, and an app never stays silent, because of an odd caller ID (contract/calling/v1 README "Caller ID"):
//   - number: each %XX escape is decoded, every character but 0-9 A-Z a-z + * # . _ - is dropped, the rest is cut to 64; nothing left is
//     "anonymous";
//   - name: each control character becomes a space, spaces are trimmed from both ends, the rest is cut to 80 characters (and trimmed again);
//     nothing left leaves the name out. Invalid UTF-8 becomes U+FFFD, as JSON would write it.
//
// contract/calling/v1/vectors.json "callers" holds the expected answers; Python and TypeScript reproduce them too.
func NormalizeCaller(number, name string) Caller {
	var b strings.Builder
	for i := 0; i < len(number) && b.Len() < 64; i++ {
		c := number[i]
		if c == '%' && i+2 < len(number) && isHex(number[i+1]) && isHex(number[i+2]) {
			c = unhex(number[i+1])<<4 | unhex(number[i+2])
			i += 2
		}
		if callerKeeps(c) {
			b.WriteByte(c)
		}
	}
	caller := Caller{Number: b.String()}
	if caller.Number == "" {
		caller.Number = "anonymous"
	}
	runes := []rune(name)
	for i, r := range runes {
		if r < 0x20 || r == 0x7f {
			runes[i] = ' '
		}
	}
	shown := []rune(strings.Trim(string(runes), " "))
	if len(shown) > MaxCallerName {
		shown = []rune(strings.TrimRight(string(shown[:MaxCallerName]), " "))
	}
	caller.Name = string(shown)
	return caller
}

// callerKeeps: the characters of the contract's caller number (^[0-9A-Za-z+*#._-]{1,64}$).
func callerKeeps(c byte) bool {
	return c >= '0' && c <= '9' || c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || strings.IndexByte("+*#._-", c) >= 0
}

func isHex(c byte) bool { return c >= '0' && c <= '9' || c >= 'a' && c <= 'f' || c >= 'A' && c <= 'F' }

func unhex(c byte) byte {
	switch {
	case c <= '9':
		return c - '0'
	case c >= 'a':
		return c - 'a' + 10
	default:
		return c - 'A' + 10
	}
}
