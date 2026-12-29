# sipp: test calls

The SIPp image (`Dockerfile`, 3.6.1) and the scenarios the engine tests use as carrier, caller and desk phone. `make-dtmf-pcap.py` makes the key tones when the image is built.

`scripts/sipp.sh build` makes the image on the test host, and `scripts/sipp.sh` runs a scenario there; nothing needs SIPp installed here. The tests in `engine/tests` that can use a local SIPp are
skipped without one. Never point a scenario at the live engine or a carrier.
