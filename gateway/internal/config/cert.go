package config

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"os"
	"sync"
	"time"
)

// Certificate is the public listener's TLS certificate (D21: always TLS). Reload reads it again when either file's mtime changed, and
// keeps the old one if the new pair does not load, so a renewal needs no restart and a half-written renewal breaks nothing.
type Certificate struct {
	certPath, keyPath string

	mu       sync.RWMutex
	cert     *tls.Certificate
	stamp    [2]time.Time
	notAfter time.Time
}

// LoadCertificate reads the pair; the gateway does not start without one.
func LoadCertificate(certPath, keyPath string) (*Certificate, error) {
	c := &Certificate{certPath: certPath, keyPath: keyPath}
	if _, err := c.Reload(); err != nil {
		return nil, err
	}
	return c, nil
}

// Reload reads the pair again if either file changed since the last load; it reports whether it took a new certificate.
func (c *Certificate) Reload() (bool, error) {
	stamp, err := c.stat()
	c.mu.RLock()
	same := err == nil && stamp == c.stamp
	c.mu.RUnlock()
	if err != nil || same {
		return false, err
	}
	pair, err := tls.LoadX509KeyPair(c.certPath, c.keyPath)
	if err != nil {
		return false, errors.New("config: the TLS certificate and key do not load as a pair")
	}
	leaf, _ := x509.ParseCertificate(pair.Certificate[0]) // LoadX509KeyPair parsed it already
	pair.Leaf = leaf
	c.mu.Lock()
	c.cert, c.stamp, c.notAfter = &pair, stamp, leaf.NotAfter
	c.mu.Unlock()
	return true, nil
}

func (c *Certificate) stat() ([2]time.Time, error) {
	var s [2]time.Time
	for i, p := range []string{c.certPath, c.keyPath} {
		info, err := os.Stat(p)
		if err != nil {
			return s, errors.New("config: the TLS certificate or key is missing")
		}
		s[i] = info.ModTime()
	}
	return s, nil
}

// GetCertificate is tls.Config's.
func (c *Certificate) GetCertificate(*tls.ClientHelloInfo) (*tls.Certificate, error) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.cert, nil
}

// NotAfter is the current certificate's expiry (status tls.not_after).
func (c *Certificate) NotAfter() time.Time {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.notAfter
}

// Watch reloads every interval until ctx ends, reporting each new certificate and each failure.
func (c *Certificate) Watch(ctx context.Context, every time.Duration, report func(changed bool, err error)) {
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			if changed, err := c.Reload(); changed || err != nil {
				report(changed, err)
			}
		}
	}
}
