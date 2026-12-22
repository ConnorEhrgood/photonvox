#!/usr/bin/env python3
"""One harmless SIP text message without sign-in to each SIP profile of this engine, from the engine itself. Reads the answer and the engine's log.
Chat on:  answer 407 (sign-in asked) or a "Processing text message" line in the log. Chat off: answer 202 and nothing in the log.
Changes nothing; the addressee ("textprobe") does not exist, so nothing can be delivered."""
import random, re, socket, subprocess, time
LOG = "/var/log/freeswitch/freeswitch.log"
fs = lambda c: subprocess.run(["fs_cli", "-x", c], capture_output=True, text=True).stdout
for name in sorted(set(re.findall(r"^\s*(\S+)\tprofile\t", fs("sofia status"), re.M))):
    m = re.search(r"^BIND-URL\s+sip:[^@]*@(\[[^\]]+\]|[^:;]+):(\d+)", fs(f"sofia status profile {name}"), re.M)
    if not m: print(f"{name:15} no address found"); continue
    st = fs(f"sofia status profile {name}"); d = re.search(r"^BIND-URL.*;maddr=([^;\s]+)", st, re.M)   # behind NAT the URL shows the outside address; maddr is the real one
    host, port = d.group(1) if d else m.group(1), int(m.group(2)); v6 = host.startswith("["); ip = host.strip("[]"); who = "textprobe%d" % random.randrange(10**6)
    s = socket.socket(socket.AF_INET6 if v6 else socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3); s.bind((ip, 0)); me = f"{host}:{s.getsockname()[1]}"
    with open(LOG, "rb") as f: f.seek(0, 2); start = f.tell()
    body = "harmless test"
    pkt = "\r\n".join([f"MESSAGE sip:{who}@{host}:{port} SIP/2.0", f"Via: SIP/2.0/UDP {me};rport;branch=z9hG4bK{random.randrange(10**12)}", "Max-Forwards: 5",
        f"From: <sip:{who}@{host}>;tag={random.randrange(10**9)}", f"To: <sip:{who}@{host}>", f"Call-ID: {random.randrange(10**15)}", "CSeq: 1 MESSAGE",
        f"Contact: <sip:{who}@{me}>", "Content-Type: text/plain", f"Content-Length: {len(body)}", "", body]).encode()
    try: s.sendto(pkt, (ip, port))
    except OSError as e: print(f"{name:15} {host}:{port}  not tested: this host may not send there ({e.strerror})"); continue
    try: code = s.recv(4096).split()[1].decode()
    except socket.timeout: code = "none"
    time.sleep(0.7)
    with open(LOG, "rb") as f: f.seek(start); seen = f"Processing text message {who}".encode() in f.read()
    print(f"{name:15} {host}:{port}  answer {code}  processed by the engine: {'yes' if seen else 'no'}  -> chat is {'OFF' if code == '202' and not seen else 'ON' if code in ('407', '401') or seen else 'unclear'}")
