# HOST LINK Bridge (C++ EXE) — TEST branch experiment

```
CPS (Python) ──TCP 127.0.0.1:2000──▶ HostLinkBridge.exe ──TCP 192.168.1.1:8501──▶ KV X310 PLC
              Host Link ASCII (CR-terminated)          Host Link ASCII (CR-terminated, CRLF replies)
```

A transparent, serialised passthrough for Keyence KV Host Link traffic.
CPS keeps sending exactly the same ASCII commands/replies as a direct
PLC connection — only the socket endpoint changes. One PLC TCP
connection is shared and auto-reconnects after a drop; concurrent CPS
clients are serialised (one transaction at a time, like the Python
`KVClient` lock). Local-only commands (never forwarded to the PLC):
`PING` / `STATUS` → `PONG|STATUS HOSTLINKBRIDGE 1.0 plc=connected|disconnected`.
On an upstream PLC failure the pending command is answered `E7` and the
next command reconnects to the PLC.

## Build

```
build.bat            (CMake if present, else MinGW g++)
HostLinkBridge.exe --self-test
```

`--self-test` runs a fake PLC and a fake CPS entirely on loopback
(ephemeral ports) and exits 0 on PASS — no PLC hardware needed.

## Run

```
HostLinkBridge.exe
  [--plc-ip 192.168.1.1] [--plc-port 8501]
  [--listen-ip 127.0.0.1] [--listen-port 2000]
  [--timeout-ms 5000] [--verbose]
```

Then start CPS routed through the bridge (either way):

```
CardProcessSystem.exe --plc-bridge
:: or
set CPS_PLC_VIA_BRIDGE=1
set CPS_PLC_BRIDGE_IP=127.0.0.1
set CPS_PLC_BRIDGE_PORT=2000
CardProcessSystem.exe
```

Without `--plc-bridge` / the env var, CPS keeps talking to the PLC
directly and this EXE is not needed. Verify the bridge is carrying
traffic with `--verbose` on the EXE (one log line per transaction);
CPS shows the PLC model as `· via HOST LINK bridge` when connected
through it.
