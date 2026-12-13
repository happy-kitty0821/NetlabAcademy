"""
simulator_core.l2.raguard
~~~~~~~~~~~~~~~~~~~~~~~~~
IPv6 RA guard on a switch: router advertisements arriving on a port whose
policy says a host is attached there are dropped, so a rogue router (or a
PC answering as one) cannot hand out prefixes or become the hosts'
default gateway.

Configuration, as on IOS::

    ipv6 nd raguard policy HOSTS          ! (config-ra-guard)#
     device-role host                     ! host (the default) | router
     trusted-port                         ! inspect nothing on this port
    interface Gi0/1
     ipv6 nd raguard attach-policy HOSTS  ! or attach-policy (the default
                                          ! policy), or ipv6 nd raguard

The state lives on the switch (``switch.__dict__["raguard"]``), so it is
saved and reloaded with the rest of the switch; drop counters are learned
at run time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from simulator_core.events import FrameDropped
from simulator_core.frames import EthernetFrame, ICMPv6Message, IPv6Packet
from simulator_core.naming import short_name

if TYPE_CHECKING:
    from simulator_core.devices.switch import Switch

DEFAULT = "default"          # the policy "attach-policy" with no name, or "ipv6 nd raguard", uses
HOST, ROUTER = "host", "router"
DROP_REASON = "RA guard: router advertisement on a host port"


@dataclass
class Policy:
    name: str
    role: Optional[str] = None      # None: not configured (a host, as on IOS)
    trusted: bool = False

    @property
    def device_role(self) -> str:
        return self.role or HOST

    @property
    def blocks(self) -> bool:
        """True when router advertisements arriving on its ports are dropped."""
        return self.device_role == HOST and not self.trusted


@dataclass
class RaGuard:
    policies: dict[str, Policy] = field(default_factory=dict)
    # port -> (policy name, how it was typed: "attach" with a name, "attach" with
    # DEFAULT for a bare attach-policy, or "short" for "ipv6 nd raguard")
    attached: dict[str, tuple[str, str]] = field(default_factory=dict)
    dropped: dict[str, int] = field(default_factory=dict)

    def policy_for(self, port: str) -> Optional[Policy]:
        entry = self.attached.get(port)
        if entry is None:
            return None
        return self.policies.get(entry[0]) or Policy(entry[0])

    def blocks(self, port: str) -> bool:
        policy = self.policy_for(port)
        return policy is not None and policy.blocks

    def ports_of(self, name: str) -> list[str]:
        return [p for p, (n, _) in self.attached.items() if n == name]

    def clear_runtime(self) -> None:
        self.dropped.clear()


def state_of(switch: "Switch") -> RaGuard:
    """The switch's RA guard state, created on first use."""
    st = switch.__dict__.get("raguard")
    if st is None:
        st = switch.__dict__["raguard"] = RaGuard()
    return st


def peek(switch) -> Optional[RaGuard]:
    return switch.__dict__.get("raguard") if switch is not None else None


def _router_advertisement(frame: EthernetFrame) -> Optional[ICMPv6Message]:
    pkt = frame.payload
    if frame.ethertype != EthernetFrame.ETHERTYPE_IPV6 or not isinstance(pkt, IPv6Packet):
        return None
    icmp = pkt.icmp
    return icmp if icmp is not None and icmp.type == ICMPv6Message.ROUTER_ADVERTISEMENT else None


def inspect(switch: "Switch", time: int, frame: EthernetFrame, port: str, vlan: int) -> bool:
    """
    Apply RA guard to a frame received on *port*.  Returns True when it is
    dropped (logged as IOS logs it, and recorded in the trace).
    """
    st = peek(switch)
    if st is None or not st.attached or _router_advertisement(frame) is None or not st.blocks(port):
        return False
    from simulator_core.cli.helpers import _cisco_mac
    from simulator_core.l3.ipv6 import fmt
    sim = switch._sim
    st.dropped[port] = st.dropped.get(port, 0) + 1
    sim.log_event(switch.device_id, "SISF", 4, "PAK_DROP",
                  f"Message dropped A={fmt(frame.payload.src)} M={_cisco_mac(frame.src_mac.value)} "
                  f"V={vlan} I={short_name(port)} P=NDP::RA Reason=Packet not authorized on port")
    sim._record(FrameDropped(time=time, seq=sim.next_seq(), device_id=switch.device_id,
                             interface_name=port, frame=frame, reason=DROP_REASON))
    return True
