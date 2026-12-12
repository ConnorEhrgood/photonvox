package registry

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"testing/iotest"
)

var gatewayDir = filepath.Join("..", "..", "..", "contract", "gateway", "v1")

type sealCase struct {
	Name, Secret, AAD, Sealed, Plaintext string
}

type gatewayVectors struct {
	Secrets map[string]string `json:"secrets"`
	HKDF    struct {
		Keys map[string]string `json:"keys"`
	} `json:"hkdf"`
	Seal struct {
		Secret     string      `json:"secret"`
		InstanceID string      `json:"instance_id"`
		Domain     string      `json:"domain"`
		Revision   json.Number `json:"revision"`
		AAD        string      `json:"aad"`
		NonceHex   string      `json:"nonce_hex"`
		Plaintext  string      `json:"plaintext"`
		Sealed     string      `json:"sealed"`
	} `json:"seal"`
	Opens   []sealCase `json:"opens"`
	Refused []sealCase `json:"refused"`
}

func readFile(t testing.TB, path string) []byte {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func vectors(t testing.TB) gatewayVectors {
	t.Helper()
	var v gatewayVectors
	if err := json.Unmarshal(readFile(t, filepath.Join(gatewayDir, "vectors.json")), &v); err != nil {
		t.Fatal(err)
	}
	return v
}

// parseAAD splits a vector's AAD into its instance, domain and revision.
func parseAAD(t *testing.T, aad string) (string, string, int64) {
	t.Helper()
	parts := strings.Split(aad, "\n")
	var rev int64
	if len(parts) != 4 || parts[0] != aadLabel {
		t.Fatalf("aad %q", aad)
	}
	fmt.Sscan(parts[3], &rev)
	return parts[1], parts[2], rev
}

func TestTheSealVectors(t *testing.T) {
	v := vectors(t)
	for name, want := range v.HKDF.Keys {
		if hex.EncodeToString(Key(v.Secrets[name])) != want {
			t.Errorf("hkdf %s", name)
		}
	}
	s := v.Seal
	rev, _ := s.Revision.Int64()
	if string(AAD(s.InstanceID, s.Domain, rev)) != s.AAD {
		t.Fatal("aad")
	}
	nonce, _ := hex.DecodeString(s.NonceHex)
	sealed, err := Seal(v.Secrets[s.Secret], s.InstanceID, s.Domain, rev, []byte(s.Plaintext), bytes.NewReader(nonce))
	if err != nil || sealed != s.Sealed {
		t.Fatalf("seal differs (%v)", err)
	}
	both := []string{v.Secrets["current"], v.Secrets["previous"]}
	if pt, ok := Unseal(both, s.InstanceID, s.Domain, rev, s.Sealed); !ok || string(pt) != s.Plaintext {
		t.Fatal("does not open")
	}
	for _, c := range v.Opens {
		inst, dom, r := parseAAD(t, c.AAD)
		if pt, ok := Unseal(both, inst, dom, r, c.Sealed); !ok || string(pt) != c.Plaintext {
			t.Errorf("%s: does not open with the current and previous secrets", c.Name)
		}
		if _, ok := Unseal(both[:1], inst, dom, r, c.Sealed); ok && c.Secret == "previous" {
			t.Errorf("%s: opened with the current secret alone", c.Name)
		}
	}
	for _, c := range v.Refused { // c.Secret is the one it is opened with
		inst, dom, r := parseAAD(t, c.AAD)
		if _, ok := Unseal([]string{v.Secrets[c.Secret]}, inst, dom, r, c.Sealed); ok {
			t.Errorf("%s: opened", c.Name)
		}
	}
	for name, bad := range map[string]string{"not base64url": s.Sealed[:40] + "=", "shorter than a nonce and a tag": s.Sealed[:37]} {
		if _, ok := Unseal(both, s.InstanceID, s.Domain, rev, bad); ok {
			t.Errorf("%s: opened", name)
		}
	}
	if _, err := Seal("x", "i", "d", 1, nil, iotest.ErrReader(errors.New("no entropy"))); err == nil {
		t.Fatal("sealed without a nonce")
	}
}

func TestACredentialNeverPrints(t *testing.T) {
	c := Credential{"TESTONLYcanary-credential-42"}
	line := Line{User: "u", Extension: "201", Name: "Ada", Ring: "app", Credential: c}
	var logged bytes.Buffer
	slog.New(slog.NewJSONHandler(&logged, nil)).Info("line", "line", line, "credential", c)
	js, _ := json.Marshal(line)
	for _, out := range []string{fmt.Sprint(c), fmt.Sprintf("%v %+v %#v %s %q", line, line, line, c, c), logged.String(), string(js)} {
		if strings.Contains(out, c.Reveal()) || !strings.Contains(out, "[redacted]") {
			t.Errorf("printed: %s", out)
		}
	}
	if c.Empty() || !(Credential{}).Empty() || c.Reveal() != "TESTONLYcanary-credential-42" {
		t.Fatal("Empty and Reveal")
	}
}
