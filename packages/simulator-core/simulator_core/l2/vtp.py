"""
simulator_core.l2.vtp
~~~~~~~~~~~~~~~~~~~~~
VTP (VLAN Trunking Protocol), versions 1 and 2.

Each switch has a VTP mode (server by default), a domain (empty = NULL),
an optional password and a configuration revision:

- A VLAN change on a server raises its revision; the switch advertises
  its VLAN database over its trunks.
- A server or client in the same domain, with the same password, takes a
  database whose revision is higher than its own (all of VLANs 1-1005:
  VLANs it has that the update lacks are deleted) -- which is why adding a
  switch with a high revision can wipe a domain's VLANs.
- A switch whose domain is NULL learns the domain from the first
  advertisement it hears on a trunk.
- Clients cannot change VLANs; transparent switches keep their own VLANs
  (revision 0) and relay advertisements: version 2 always, version 1 only
  within their own domain.  "off" neither applies nor relays.
- Extended VLANs (1006-4094) need transparent (or off) mode in VTP 1/2.
- Changing the domain or going transparent resets the revision to 0.

Advertisements travel as soon as something changes (Simulation.run_vtp);
pruning is accepted and shown but prunes nothing.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: VLANs VTP version 1 / 2 carries; above this are extended VLANs.
MAX_NORMAL_VLAN = 1005

MODE_NAMES = {"server": "Server", "client": "Client", "transparent": "Transparent", "off": "Off"}


@dataclass
class VTPState:
    mode: str = "server"
    domain: str = ""                # "" = NULL
    password: str = ""
    version: int = 1
    pruning: bool = False
    revision: int = 0
    updater: str = "0.0.0.0"        # who made the last change (management IP)
    last_modified: float = 0.0      # lab time
    # Counters for "show vtp counters".
    summary_out: int = field(default=0, repr=False)
    subset_out: int = field(default=0, repr=False)
    summary_in: int = field(default=0, repr=False)
    subset_in: int = field(default=0, repr=False)

    @property
    def shares(self) -> bool:
        """Takes part in a VTP domain (server or client)."""
        return self.mode in ("server", "client")

    def to_dict(self) -> dict:
        return {"mode": self.mode, "domain": self.domain, "password": self.password,
                "version": self.version, "pruning": self.pruning, "revision": self.revision}

    @classmethod
    def from_dict(cls, data: dict) -> "VTPState":
        state = cls()
        if data.get("mode") in MODE_NAMES:
            state.mode = data["mode"]
        state.domain = str(data.get("domain") or "")[:32]
        state.password = str(data.get("password") or "")[:64]
        state.version = 2 if data.get("version") == 2 else 1
        state.pruning = bool(data.get("pruning"))
        try:
            state.revision = max(0, int(data.get("revision") or 0))
        except (TypeError, ValueError):
            state.revision = 0
        return state
