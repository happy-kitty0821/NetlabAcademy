"""Authentication keys never leave the device in the trace.

OSPF (interface and virtual-link keys, plain text and MD5) and HSRP, VRRP
and GLBP keys stay out of the serialised trace and out of ``repr`` of a
packet, while the routers still use them to authenticate each other.
"""
from __future__ import annotations

import json

from simulator_core.frames import GLBPMessage, HSRPMessage, OSPFHello, VRRPMessage
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_fhrp_hsrp import PAIR, lab, state
from tests.test_fhrp_vrrp_glbp import GLBP, VRRP
from tests.test_ospf import conf, nbr_states, pair
from tests.test_ospf_advanced import far_area, ospf_routes


def payloads(sim, cls):
    out = []
    for e in sim.trace:
        packet = getattr(getattr(e, "frame", None), "payload", None)
        if isinstance(getattr(packet, "payload", None), cls):
            out.append(packet.payload)
    return out


def assert_hidden(sim, cls, *keys):
    sent = payloads(sim, cls)
    assert sent, f"no {cls.__name__} in the trace"
    text = json.dumps(trace_to_json(sim.trace))
    shown = " ".join(repr(m) for m in sent)
    for key in keys:
        # Booleans, so a failure does not make pytest diff the whole trace.
        in_trace, in_repr = key in text, key in shown
        assert not in_trace, f"{key} is in the serialised trace"
        assert not in_repr, f"{key} is in repr() of a packet"
    return sent


def test_ospf_plain_text_key_is_not_serialised():
    sim = pair()
    for dev in ("r1", "r2"):
        conf(sim, dev, "interface gi0/0", "ip ospf authentication",
             "ip ospf authentication-key PLAINKY")
    sim.advance_time(60)
    assert "FULL" in " ".join(nbr_states(sim, "r1").values()), "the key still authenticates"
    sent = assert_hidden(sim, OSPFHello, "PLAINKY")
    assert any(h.auth_type == 1 for h in sent)
    again = [getattr(getattr(e, "frame", None), "payload", None)
             for e in trace_from_json(trace_to_json(sim.trace))]
    again = [p.payload for p in again if isinstance(getattr(p, "payload", None), OSPFHello)]
    assert again and all(h.auth_key == "" for h in again)
    assert {h.auth_type for h in again} >= {1}, "the type stays in the header"


def test_ospf_md5_and_virtual_link_keys_are_not_serialised():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3 authentication message-digest",
                       "area 1 virtual-link 3.3.3.3 message-digest-key 1 md5 VLINKMD5"),
                   r3=("area 1 virtual-link 2.2.2.2 authentication message-digest",
                       "area 1 virtual-link 2.2.2.2 message-digest-key 1 md5 VLINKMD5"))
    assert "4.4.4.4/32" in ospf_routes(sim, "r1"), "the virtual link authenticates"
    sent = assert_hidden(sim, OSPFHello, "VLINKMD5")
    assert any(h.auth_type == 2 and h.key_id == 1 for h in sent)


def test_hsrp_keys_are_not_serialised():
    sim = lab([*PAIR[0], "standby 1 authentication md5 key-string HSRPMD5"],
              [*PAIR[1], "standby 1 authentication md5 key-string HSRPMD5"])
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Standby")
    assert_hidden(sim, HSRPMessage, "HSRPMD5")

    sim = lab([*PAIR[0], "standby 1 authentication text HSRPTXT"],
              [*PAIR[1], "standby 1 authentication text HSRPTXT"])
    sim.advance_time(40)
    assert_hidden(sim, HSRPMessage, "HSRPTXT")


def test_vrrp_and_glbp_keys_are_not_serialised():
    sim = lab([*VRRP[0], "vrrp 1 authentication text VRRPKEY"],
              [*VRRP[1], "vrrp 1 authentication text VRRPKEY"])
    sim.advance_time(40)
    assert_hidden(sim, VRRPMessage, "VRRPKEY")

    sim = lab([*GLBP[0], "glbp 1 authentication md5 key-string GLBPKEY"],
              [*GLBP[1], "glbp 1 authentication md5 key-string GLBPKEY"])
    sim.advance_time(40)
    assert_hidden(sim, GLBPMessage, "GLBPKEY")
