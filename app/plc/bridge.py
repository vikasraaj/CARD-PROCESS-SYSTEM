"""Optional HOST LINK bridge endpoint resolution.

Topology when the bridge is enabled (see ``hostlink_bridge/``)::

    CPS --TCP 127.0.0.1:2000--> HOST LINK C++ EXE --TCP PLC_IP:8501--> KV PLC

The bridge is a transparent Host Link passthrough: CPS still sends the
exact same ASCII commands and receives the exact same replies, it only
connects to the bridge instead of to the PLC.  Enabling it is opt-in so
the default direct CPS -> PLC path is unchanged:

* ``CPS_PLC_VIA_BRIDGE=1`` (or ``--plc-bridge`` on the command line)
* ``CPS_PLC_BRIDGE_IP`` / ``CPS_PLC_BRIDGE_PORT`` override the defaults
  (``127.0.0.1`` / ``2000``).

This module is pure stdlib on purpose: it is unit-tested without Qt or a
live PLC.
"""

from __future__ import annotations

import os
from typing import Mapping

#: Friendly name shown in status/log text when routing via the bridge.
PLC_BRIDGE_NAME = "HOST LINK bridge"

PLC_BRIDGE_DEFAULT_IP = "127.0.0.1"
PLC_BRIDGE_DEFAULT_PORT = 2000

ENV_VIA_BRIDGE = "CPS_PLC_VIA_BRIDGE"
ENV_BRIDGE_IP = "CPS_PLC_BRIDGE_IP"
ENV_BRIDGE_PORT = "CPS_PLC_BRIDGE_PORT"

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def bridge_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """True when CPS should connect to the HOST LINK bridge, not the PLC."""
    env = os.environ if environ is None else environ
    return str(env.get(ENV_VIA_BRIDGE, "")).strip().lower() in _TRUE_VALUES


def _valid_port(text: object) -> int | None:
    try:
        port = int(str(text).strip())
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def plc_endpoint(
    plc_ip: str,
    plc_port: int,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, int, bool]:
    """Return ``(host, port, via_bridge)`` CPS should actually connect to.

    Without the bridge this is exactly ``(plc_ip, plc_port, False)``.
    With it, the endpoint is the bridge (env-overridable, invalid values
    fall back to the defaults in the topology diagram).
    """
    env = os.environ if environ is None else environ
    if not bridge_enabled(env):
        return plc_ip, plc_port, False
    ip = str(env.get(ENV_BRIDGE_IP, "")).strip() or PLC_BRIDGE_DEFAULT_IP
    port = _valid_port(env.get(ENV_BRIDGE_PORT)) or PLC_BRIDGE_DEFAULT_PORT
    return ip, port, True
