"""HOST LINK bridge endpoint resolution + live EXE passthrough test.

The integration test needs the compiled bridge (hostlink_bridge/build.bat);
it is skipped when HostLinkBridge.exe is not present.
"""

import socket
import subprocess
import threading
import time
import unittest
from pathlib import Path

from app.plc.bridge import (
    PLC_BRIDGE_DEFAULT_IP,
    PLC_BRIDGE_DEFAULT_PORT,
    bridge_enabled,
    plc_endpoint,
)

ROOT = Path(__file__).resolve().parent.parent
EXE_CANDIDATES = [
    ROOT / "hostlink_bridge" / "HostLinkBridge.exe",
    ROOT / "dist" / "HostLinkBridge.exe",
]


class BridgeEndpointTests(unittest.TestCase):
    def test_direct_by_default(self) -> None:
        self.assertFalse(bridge_enabled({}))
        self.assertEqual(
            plc_endpoint("192.168.1.1", 8501, {}),
            ("192.168.1.1", 8501, False),
        )

    def test_bridge_endpoint_defaults(self) -> None:
        env = {"CPS_PLC_VIA_BRIDGE": "1"}
        self.assertTrue(bridge_enabled(env))
        self.assertEqual(
            plc_endpoint("192.168.1.1", 8501, env),
            (PLC_BRIDGE_DEFAULT_IP, PLC_BRIDGE_DEFAULT_PORT, True),
        )
        self.assertEqual((PLC_BRIDGE_DEFAULT_IP, PLC_BRIDGE_DEFAULT_PORT), ("127.0.0.1", 2000))

    def test_bridge_endpoint_env_overrides(self) -> None:
        env = {
            "CPS_PLC_VIA_BRIDGE": "true",
            "CPS_PLC_BRIDGE_IP": "127.0.0.1",
            "CPS_PLC_BRIDGE_PORT": "2100",
        }
        self.assertEqual(
            plc_endpoint("192.168.1.1", 8501, env), ("127.0.0.1", 2100, True)
        )

    def test_bridge_invalid_port_falls_back(self) -> None:
        for bad in ("0", "99999", "abc", ""):
            env = {"CPS_PLC_VIA_BRIDGE": "yes", "CPS_PLC_BRIDGE_PORT": bad}
            self.assertEqual(plc_endpoint("192.168.1.1", 8501, env)[1], 2000)

    def test_bridge_disabled_values(self) -> None:
        for value in ("0", "false", "no", "", "off"):
            self.assertFalse(bridge_enabled({"CPS_PLC_VIA_BRIDGE": value}))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _FakePlc(threading.Thread):
    """Minimal Host Link PLC: ?K -> 59 (KV-X310), RD -> 1, WR -> OK."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.port = self.listener.getsockname()[1]
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()
        try:
            self.listener.close()
        except OSError:
            pass

    def run(self) -> None:
        self.listener.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _ = self.listener.accept()
            except (socket.timeout, OSError):
                continue
            with conn:
                buffer = b""
                conn.settimeout(5)
                try:
                    while not self._stop.is_set():
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buffer += chunk
                        buffer = buffer.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                        while b"\n" in buffer:
                            line_bytes, _, buffer = buffer.partition(b"\n")
                            cmd = line_bytes.decode("ascii").strip()
                            if not cmd:
                                continue
                            reply = "59" if cmd == "?K" else "OK" if cmd.startswith("WR ") else "1" if cmd.startswith("RD ") else "E1"
                            conn.sendall(reply.encode() + b"\r\n")
                except OSError:
                    pass


@unittest.skipUnless(
    any(p.is_file() for p in EXE_CANDIDATES),
    "HostLinkBridge.exe not built (run hostlink_bridge/build.bat)",
)
class BridgeExeIntegrationTests(unittest.TestCase):
    def test_cps_traffic_passthrough(self) -> None:
        exe = next(p for p in EXE_CANDIDATES if p.is_file())
        fake = _FakePlc()
        fake.start()
        listen_port = _free_port()
        proc = subprocess.Popen(
            [
                str(exe),
                "--plc-ip", "127.0.0.1",
                "--plc-port", str(fake.port),
                "--listen-ip", "127.0.0.1",
                "--listen-port", str(listen_port),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            client = None
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    client = socket.create_connection(("127.0.0.1", listen_port), timeout=1)
                    break
                except OSError:
                    time.sleep(0.1)
            self.assertIsNotNone(client, "bridge did not start listening")
            with client:
                client.settimeout(5)
                buffer = b""

                def exchange(cmd: bytes) -> str:
                    nonlocal buffer
                    client.sendall(cmd)
                    while b"\n" not in buffer:
                        chunk = client.recv(4096)
                        self.assertTrue(chunk, "bridge closed connection")
                        buffer += chunk
                    line, _, buffer = buffer.partition(b"\n")
                    return line.decode("ascii").strip()

                # CPS style: CR-terminated command, CRLF reply.
                self.assertEqual(exchange(b"?K\r"), "59")
                self.assertEqual(exchange(b"RD R1500\r"), "1")
                self.assertEqual(exchange(b"WR R1508 1\r"), "OK")
                self.assertTrue(exchange(b"PING\r").startswith("PONG HOSTLINKBRIDGE"))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            fake.stop()


if __name__ == "__main__":
    unittest.main()
