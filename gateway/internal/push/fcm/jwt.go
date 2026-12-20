package fcm

import (
	"crypto"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"time"
)

// jwtLifetime is how long the assertion is good for: Google accepts at most an hour.
const jwtLifetime = time.Hour

// assertion is the signed JWT the token endpoint exchanges for an access token (RFC 7523): RS256, with the account's key id as `kid`, and the
// claims iss (the account), scope (FCM's), aud (its token URI), iat and exp (an hour later).
func (a *Account) assertion(now time.Time) (string, error) {
	enc := base64.RawURLEncoding.EncodeToString
	header, _ := json.Marshal(map[string]string{"alg": "RS256", "typ": "JWT", "kid": a.keyID})
	claims, _ := json.Marshal(map[string]any{"iss": a.ClientEmail, "scope": scope, "aud": a.TokenURI, "iat": now.Unix(), "exp": now.Add(jwtLifetime).Unix()})
	signed := enc(header) + "." + enc(claims)
	digest := sha256.Sum256([]byte(signed))
	sig, err := rsa.SignPKCS1v15(nil, a.key, crypto.SHA256, digest[:]) // the random source is legacy: PKCS #1 v1.5 signatures are deterministic
	if err != nil {
		return "", err
	}
	return signed + "." + enc(sig), nil
}
