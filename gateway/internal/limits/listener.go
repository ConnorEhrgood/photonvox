package limits

import (
	"net"
	"net/netip"
	"sync"
)

// Listener caps the connections a listener holds before they are upgraded (P12 security review, 2026-12-12): at most perIP from one
// address (an IPv6 address by its /64, IPKey) and total from all addresses together. A connection over either cap is closed at Accept,
// before its TLS handshake, so nobody can hold more than that many while net/http waits up to its ReadHeaderTimeout for each one's
// handshake and request (the hub's own caps per address and in all apply only once a socket is upgraded). A connection gives its place
// back when it is closed, or when it is upgraded (Upgraded): an upgraded socket then counts under the hub's caps instead.
type Listener struct {
	net.Listener
	pending *Counter
	total   int
	refused func(netip.Addr)
}

// NewListener wraps l. refused is told the address of each connection closed at Accept (it must not block).
func NewListener(l net.Listener, perIP, total int, refused func(netip.Addr)) *Listener {
	return &Listener{Listener: l, pending: NewCounter(perIP), total: total, refused: refused}
}

// Accept returns the next connection within the caps; one over a cap is closed and the next one waited for. An error is the listener's.
func (l *Listener) Accept() (net.Conn, error) {
	for {
		c, err := l.Listener.Accept()
		if err != nil {
			return nil, err
		}
		ip := addrOf(c.RemoteAddr())
		key := IPKey(ip)
		if !l.pending.AcquireWithin(key, l.total) {
			c.Close()
			l.refused(ip)
			continue
		}
		return &pendingConn{Conn: c, l: l, key: key}, nil
	}
}

// Upgraded gives back the place of a connection that was upgraded (http.Server's ConnState with StateHijacked). c is what ConnState
// names: the TLS connection over one this listener returned (its NetConn), or that connection itself; anything else is left alone.
func (l *Listener) Upgraded(c net.Conn) {
	if t, ok := c.(interface{ NetConn() net.Conn }); ok {
		c = t.NetConn()
	}
	if p, ok := c.(*pendingConn); ok && p.l == l {
		p.release()
	}
}

// Pending is the number of connections held now that were neither closed nor upgraded.
func (l *Listener) Pending() int { return l.pending.Total() }

// addrOf is a connection's remote address. A TCP connection always has one; anything else counts as the zero address, all together.
func addrOf(a net.Addr) netip.Addr {
	if t, ok := a.(*net.TCPAddr); ok {
		return t.AddrPort().Addr()
	}
	return netip.Addr{}
}

type pendingConn struct {
	net.Conn
	l    *Listener
	key  string
	once sync.Once
}

func (c *pendingConn) release() { c.once.Do(func() { c.l.pending.Release(c.key) }) }

// Close closes the connection and gives back its place (once, even after Upgraded).
func (c *pendingConn) Close() error {
	c.release()
	return c.Conn.Close()
}
