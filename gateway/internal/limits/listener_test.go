package limits

import (
	"crypto/tls"
	"errors"
	"net"
	"net/netip"
	"os"
	"sync"
	"testing"
	"time"
)

// fakeListener hands out connections with the remote addresses queued, then its error.
type fakeListener struct {
	mu    sync.Mutex
	addrs []net.Addr
	err   error
}

func (f *fakeListener) Accept() (net.Conn, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.addrs) == 0 {
		return nil, f.err
	}
	a := f.addrs[0]
	f.addrs = f.addrs[1:]
	return &fakeConn{remote: a}, nil
}
func (f *fakeListener) Close() error   { return nil }
func (f *fakeListener) Addr() net.Addr { return &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 8443} }

type fakeConn struct {
	net.Conn
	remote net.Addr
	closed bool
}

func (c *fakeConn) RemoteAddr() net.Addr { return c.remote }
func (c *fakeConn) Close() error         { c.closed = true; return nil }

func tcp(s string) net.Addr { return net.TCPAddrFromAddrPort(netip.MustParseAddrPort(s)) }

var errDone = errors.New("listener closed")

func TestTheListenerCapsConnectionsPerAddressAndInAll(t *testing.T) {
	f := &fakeListener{err: errDone}
	var refused []string
	l := NewListener(f, 2, 3, func(ip netip.Addr) { refused = append(refused, ip.String()) })
	accept := func(a net.Addr) net.Conn {
		t.Helper()
		f.addrs = append(f.addrs, a)
		c, err := l.Accept()
		if err != nil {
			t.Fatalf("%v: %v", a, err)
		}
		return c
	}
	a1 := accept(tcp("198.51.100.7:40001"))
	a2 := accept(tcp("198.51.100.7:40002"))
	// A third from the same address is closed at once, and Accept goes on to the next connection, from another address.
	f.addrs = append(f.addrs, tcp("198.51.100.7:40003"))
	b1 := accept(tcp("[2001:db8:1:2::9]:40004"))
	if len(refused) != 1 || refused[0] != "198.51.100.7" || l.Pending() != 3 {
		t.Fatalf("refused %v, pending %d", refused, l.Pending())
	}
	// Three in all: a fourth, from an address that holds none, is refused too.
	f.addrs = append(f.addrs, tcp("203.0.113.5:40005"))
	if _, err := l.Accept(); err != errDone || len(refused) != 2 || refused[1] != "203.0.113.5" {
		t.Fatalf("Accept: %v, refused %v", err, refused)
	}
	// Closing one gives its place back, once.
	a1.Close()
	a1.Close()
	if l.Pending() != 2 {
		t.Fatalf("pending %d after a close", l.Pending())
	}
	// An IPv6 address counts by its /64: another address in it is the second, and a third is refused with room left in all.
	accept(tcp("[2001:db8:1:2::77]:40006"))
	a2.Close()
	f.addrs = append(f.addrs, tcp("[2001:db8:1:2::99]:40007"))
	if _, err := l.Accept(); err != errDone || len(refused) != 3 || refused[2] != "2001:db8:1:2::99" || l.Pending() != 2 {
		t.Fatalf("Accept: %v, refused %v, pending %d", err, refused, l.Pending())
	}
	// An upgraded connection gives its place back too, as ConnState names it: the TLS connection over it, or itself; a close after that
	// gives back nothing more.
	l.Upgraded(tls.Server(b1, &tls.Config{}))
	if l.Pending() != 1 {
		t.Fatalf("pending %d after an upgrade", l.Pending())
	}
	b1.Close()
	if l.Pending() != 1 {
		t.Fatalf("pending %d after a close of an upgraded connection", l.Pending())
	}
	c := accept(tcp("203.0.113.5:40008"))
	l.Upgraded(c)
	if l.Pending() != 1 {
		t.Fatalf("pending %d", l.Pending())
	}
	// Anything else is left alone: a connection of another listener, one of no listener.
	other := NewListener(&fakeListener{addrs: []net.Addr{tcp("192.0.2.1:1")}}, 1, 1, func(netip.Addr) {})
	oc, _ := other.Accept()
	l.Upgraded(oc)
	l.Upgraded(&fakeConn{remote: tcp("192.0.2.1:2")})
	if l.Pending() != 1 || other.Pending() != 1 {
		t.Fatalf("pending %d and %d", l.Pending(), other.Pending())
	}
}

func TestTheListenerClosesARefusedConnectionAndCountsAnAddressItCannotReadTogether(t *testing.T) {
	f := &fakeListener{addrs: []net.Addr{&net.UnixAddr{Name: "@a", Net: "unix"}, &net.UnixAddr{Name: "@b", Net: "unix"}}, err: errDone}
	var refused []netip.Addr
	l := NewListener(f, 1, 10, func(ip netip.Addr) { refused = append(refused, ip) })
	c, err := l.Accept()
	if err != nil {
		t.Fatal(err)
	}
	inner := c.(*pendingConn).Conn.(*fakeConn)
	if _, err := l.Accept(); err != errDone || len(refused) != 1 || refused[0].IsValid() {
		t.Fatalf("%v %v", err, refused)
	}
	if inner.closed {
		t.Fatal("the held connection was closed")
	}
	c.Close()
	if !inner.closed || l.Pending() != 0 {
		t.Fatal("Close reaches the connection and gives its place back")
	}
}

// Over real TCP: the excess is closed before anyone reads from it, and the client sees the close at once.
func TestTheListenerOverTCP(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	l := NewListener(ln, 1, 10, func(netip.Addr) {})
	defer l.Close()
	held := make(chan net.Conn, 2)
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			held <- c
		}
	}()
	first, _ := net.Dial("tcp", ln.Addr().String())
	defer first.Close()
	<-held
	second, _ := net.Dial("tcp", ln.Addr().String())
	defer second.Close()
	second.SetReadDeadline(time.Now().Add(5 * time.Second))
	if _, err := second.Read(make([]byte, 1)); err == nil || errors.Is(err, os.ErrDeadlineExceeded) {
		t.Fatalf("the second connection from one address was not closed at once: %v", err)
	}
	first.SetReadDeadline(time.Now().Add(100 * time.Millisecond))
	if _, err := first.Read(make([]byte, 1)); !errors.Is(err, os.ErrDeadlineExceeded) {
		t.Fatalf("the first connection was not held: %v", err)
	}
}
