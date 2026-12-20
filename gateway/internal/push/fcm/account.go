// Package fcm sends the gateway's pushes through Firebase Cloud Messaging's HTTP v1 API, with the Go standard library only
// (docs/A1-PLAN.md §10.9; docs/A3-ANDROID.md "The push message"):
//
//	POST https://fcm.googleapis.com/v1/projects/<project_id>/messages:send
//	Authorization: Bearer <an OAuth2 access token>
//
// The access token comes from the service account (Account): a JWT signed RS256 with its private key is exchanged at its token URI
// (https://oauth2.googleapis.com/token) for a token that lasts an hour, which the Sender keeps until shortly before it ends (token.go).
//
// The service account's key file is a credential like the gateway's secret: root 0600 on the engine (gateway/install.sh), handed to the unit by
// systemd's LoadCredential=, read once at start, and never printed or logged. Account never prints (String, GoString, LogValue and
// MarshalJSON say "[redacted]"), and its errors name what was wrong with the file, never what it held.
package fcm

import (
	"crypto/rsa"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"log/slog"
	"net/url"
	"regexp"
	"strings"
)

// MaxAccountBytes is the largest key file read (a real one is about 2.4 KiB).
const MaxAccountBytes = 16 << 10

// scope is the OAuth2 scope FCM's HTTP v1 API needs.
const scope = "https://www.googleapis.com/auth/firebase.messaging"

var (
	reProject = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`) // a Firebase project id: 6 to 30 characters (the URL's path holds it)
	reEmail   = regexp.MustCompile(`^[A-Za-z0-9._%+-]{1,128}@[A-Za-z0-9.-]{1,253}$`)
	reKeyID   = regexp.MustCompile(`^[0-9A-Za-z_-]{0,64}$`)
)

// Account is a Google service account's key file, read and checked: the project to send for, who signs the JWT, where it is exchanged, and the
// RSA private key.
type Account struct {
	ProjectID   string
	ClientEmail string
	TokenURI    string // the JWT's audience and, unless the Sender is told another (tests), where it is posted
	keyID       string
	key         *rsa.PrivateKey
}

// ParseAccount reads a service account key file (the JSON Google's console gives): type service_account, a project id in Firebase's form, a
// client email, an https token URI, and an RSA private key in PKCS #8 PEM (PKCS #1 is accepted too). A problem is named by what it is, never by
// the file's content.
func ParseAccount(raw []byte) (*Account, error) {
	if len(raw) > MaxAccountBytes {
		return nil, errors.New("the service account file is too large to be one")
	}
	var f struct {
		Type         string `json:"type"`
		ProjectID    string `json:"project_id"`
		PrivateKeyID string `json:"private_key_id"`
		PrivateKey   string `json:"private_key"`
		ClientEmail  string `json:"client_email"`
		TokenURI     string `json:"token_uri"`
	}
	if err := json.Unmarshal(raw, &f); err != nil {
		return nil, errors.New("the service account file is not JSON")
	}
	u, uerr := url.Parse(f.TokenURI)
	switch {
	case f.Type != "service_account":
		return nil, errors.New("the file is not a service account key (its type is not service_account)")
	case !reProject.MatchString(f.ProjectID):
		return nil, errors.New("the service account's project_id is not a Firebase project id")
	case !reEmail.MatchString(f.ClientEmail):
		return nil, errors.New("the service account's client_email is not an email address")
	case !reKeyID.MatchString(f.PrivateKeyID):
		return nil, errors.New("the service account's private_key_id is not in its usual form")
	case uerr != nil || u.Scheme != "https" || u.Host == "" || u.User != nil || u.Fragment != "":
		return nil, errors.New("the service account's token_uri is not an https URL")
	}
	key, err := privateKey(f.PrivateKey)
	if err != nil {
		return nil, err
	}
	return &Account{ProjectID: f.ProjectID, ClientEmail: f.ClientEmail, TokenURI: f.TokenURI, keyID: f.PrivateKeyID, key: key}, nil
}

// privateKey is the RSA key in a PEM block.
func privateKey(pemText string) (*rsa.PrivateKey, error) {
	block, _ := pem.Decode([]byte(strings.TrimSpace(pemText)))
	if block == nil {
		return nil, errors.New("the service account's private_key is not PEM")
	}
	if k, err := x509.ParsePKCS8PrivateKey(block.Bytes); err == nil {
		if rk, ok := k.(*rsa.PrivateKey); ok {
			return rk, nil
		}
		return nil, errors.New("the service account's private_key is not an RSA key")
	}
	if rk, err := x509.ParsePKCS1PrivateKey(block.Bytes); err == nil {
		return rk, nil
	}
	return nil, errors.New("the service account's private_key cannot be read")
}

const redacted = "[redacted]"

func (*Account) String() string               { return redacted }
func (*Account) GoString() string             { return redacted }
func (*Account) LogValue() slog.Value         { return slog.StringValue(redacted) }
func (*Account) MarshalJSON() ([]byte, error) { return []byte(`"` + redacted + `"`), nil }
