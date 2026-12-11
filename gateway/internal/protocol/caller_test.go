package protocol

import (
	"path/filepath"
	"testing"
)

// contract/calling/v1/vectors.json "callers": what NormalizeCaller makes of a From header's user part and display name, and that a ring
// carrying it is never refused (a caller ID outside the contract's form would otherwise leave the app silent).
func TestNormalizeCallerReproducesTheVectors(t *testing.T) {
	var v struct {
		Callers []struct {
			Number string  `json:"number"`
			Name   *string `json:"name"`
			From   Caller  `json:"from"`
		} `json:"callers"`
	}
	readVectors(t, filepath.Join(callingDir, "vectors.json"), &v)
	if len(v.Callers) == 0 {
		t.Fatal("no caller vectors")
	}
	for _, c := range v.Callers {
		name := ""
		if c.Name != nil {
			name = *c.Name
		}
		got := NormalizeCaller(c.Number, name)
		if got != c.From {
			t.Errorf("%q %q: got %+v, want %+v", c.Number, name, got, c.From)
		}
		ring := Ring{CallID: "a7d03e5b-6c19-4f82-9e47-1b8c5d2f0a63", From: got, SDP: "v=0\r\n", ICE: ICEConfig{Servers: []ICEServer{}, TTLS: 14400}}
		if _, err := Encode(Message{ID: "g-1", TS: "2026-12-15T14:03:11.402Z", Body: ring}, ToDevice); err != nil {
			t.Errorf("%q %q: the ring is refused: %v", c.Number, name, err)
		}
	}
}

func TestNormalizeCallerMakesInvalidUTF8WhatJSONWouldWrite(t *testing.T) {
	if got := NormalizeCaller("201", "Ada\xffPark"); got.Name != "Ada�Park" {
		t.Errorf("got %q", got.Name)
	}
}
