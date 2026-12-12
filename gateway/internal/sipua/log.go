package sipua

import (
	"context"
	"log/slog"
	"sync/atomic"

	"github.com/emiago/sipgo/sip"
)

// sipgo logs through one process-wide logger (sip.SetDefaultLogger), and some of its lines carry SIP text (a message it could not parse,
// a request's start line). Every line it writes goes through the gateway's own logger, so logx's redaction applies, and nothing below Warn
// is kept: there is no SIP trace (docs/A1-PLAN.md §10.8). Until a UA names its logger, sipgo's lines are dropped.
var sipgoLog = &bridge{}

func init() { sip.SetDefaultLogger(slog.New(sipgoLog)) }

// bridge is a slog.Handler that forwards Warn and above to the handler set last (atomically, so many UAs and tests can share it).
type bridge struct{ target atomic.Pointer[slog.Handler] }

func (b *bridge) set(h slog.Handler) { b.target.Store(&h) }

func (b *bridge) Enabled(_ context.Context, l slog.Level) bool {
	return l >= slog.LevelWarn && b.target.Load() != nil
}

func (b *bridge) Handle(ctx context.Context, r slog.Record) error { return b.handle(ctx, r, nil) }

func (b *bridge) handle(ctx context.Context, r slog.Record, attrs []slog.Attr) error {
	t := b.target.Load()
	if t == nil || r.Level < slog.LevelWarn {
		return nil
	}
	h := (*t).WithAttrs(append([]slog.Attr{slog.String("component", "sipgo")}, attrs...))
	return h.Handle(ctx, r)
}

func (b *bridge) WithAttrs(attrs []slog.Attr) slog.Handler { return &bridgeWith{b: b, attrs: attrs} }
func (b *bridge) WithGroup(string) slog.Handler            { return b } // groups are flattened: the redaction reads every key alike

type bridgeWith struct {
	b     *bridge
	attrs []slog.Attr
}

func (w *bridgeWith) Enabled(ctx context.Context, l slog.Level) bool { return w.b.Enabled(ctx, l) }
func (w *bridgeWith) Handle(ctx context.Context, r slog.Record) error {
	return w.b.handle(ctx, r, w.attrs)
}
func (w *bridgeWith) WithAttrs(attrs []slog.Attr) slog.Handler {
	return &bridgeWith{b: w.b, attrs: append(append([]slog.Attr{}, w.attrs...), attrs...)}
}
func (w *bridgeWith) WithGroup(string) slog.Handler { return w }
