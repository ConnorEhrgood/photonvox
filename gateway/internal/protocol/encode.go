package protocol

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"time"
)

// Encode writes m as one frame for the side d, with Type taken from the body. It decodes its own output first, so a frame the other side
// would refuse (a nil list where the contract wants [], a field out of range) is an error here and never goes out.
func Encode(m Message, d Direction) ([]byte, error) {
	if m.Body == nil {
		return nil, errors.New("protocol: a message needs a body")
	}
	m.Type = m.Body.MessageType()
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(m); err != nil {
		return nil, fmt.Errorf("protocol: %s: %w", m.Type, err)
	}
	frame := bytes.TrimSuffix(buf.Bytes(), []byte("\n"))
	if _, err := Decode(frame, d); err != nil {
		return nil, fmt.Errorf("protocol: %s would be refused: %w", m.Type, err)
	}
	return frame, nil
}

// TimestampLayout is the contract's time: RFC 3339 in UTC with milliseconds.
const TimestampLayout = "2006-01-02T15:04:05.000Z"

// Timestamp formats t as the contract wants it (ts, server_time, since).
func Timestamp(t time.Time) string { return t.UTC().Format(TimestampLayout) }
