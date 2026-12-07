"""
A small finished lab for the automatic-check tests:

    PC1 (DHCP) ── Fa0/1  SW1  Fa0/2 ── PC2 10.0.10.20/24
                         │ Gi0/1 (trunk)       │ Fa0/24 (VLAN 10)
                         │                     R1 Gi0/0 10.0.10.1/24, DHCP pool
                       Gi0/1 SW2

SW1 has VLAN 10 "STAFF" and is its spanning-tree root; R1 has a static route.
"""

from __future__ import annotations

SW1 = """hostname SW1
!
spanning-tree vlan 10 priority 4096
!
interface FastEthernet0/1
 switchport access vlan 10
 switchport mode access
!
interface FastEthernet0/2
 switchport access vlan 10
 switchport mode access
!
interface FastEthernet0/24
 switchport access vlan 10
 switchport mode access
!
interface FastEthernet0/23
 shutdown
!
interface GigabitEthernet0/1
 switchport mode trunk
!
end
"""

SW2 = """hostname SW2
!
interface GigabitEthernet0/1
 switchport mode trunk
!
end
"""

R1 = """hostname R1
!
ip dhcp excluded-address 10.0.10.1 10.0.10.99
!
ip dhcp pool STAFF
 network 10.0.10.0 255.255.255.0
 default-router 10.0.10.1
!
interface GigabitEthernet0/0
 ip address 10.0.10.1 255.255.255.0
 no shutdown
!
ip route 192.168.99.0 255.255.255.0 10.0.10.254
!
end
"""


def _node(node_id, catalog, model, hostname, **data):
    return {"id": node_id, "type": catalog, "position": {"x": 0, "y": 0},
            "data": {"hostname": hostname, "model": model, "catalogId": catalog, **data}}


def _edge(edge_id, source, port_a, target, port_b):
    return {"id": edge_id, "source": source, "target": target, "type": "lab",
            "data": {"ifaceA": port_a, "ifaceB": port_b}}


STARTER = {
    "nodes": [
        _node("pc1", "cisco-pc", "host", "PC1"),
        _node("pc2", "cisco-pc", "host", "PC2"),
        _node("sw1", "cisco-2960", "switch", "SW1"),
        _node("sw2", "cisco-2960", "switch", "SW2"),
        _node("r1", "cisco-2911", "router", "R1"),
    ],
    "edges": [
        _edge("e1", "pc1", "eth0", "sw1", "Fa0/1"),
        _edge("e2", "pc2", "eth0", "sw1", "Fa0/2"),
        _edge("e3", "sw1", "Gi0/1", "sw2", "Gi0/1"),
        _edge("e4", "r1", "Gi0/0", "sw1", "Fa0/24"),
    ],
}


def finished() -> dict:
    """The starting lab with the student's work saved."""
    import copy
    canvas = copy.deepcopy(STARTER)
    data = {n["id"]: n["data"] for n in canvas["nodes"]}
    data["pc1"]["dhcp"] = True
    data["pc2"].update(ip="10.0.10.20/24", gateway="10.0.10.1")
    data["sw1"]["config"] = {"startup_config": SW1, "vlans": [{"id": 10, "name": "STAFF"}]}
    data["sw2"]["config"] = {"startup_config": SW2, "vlans": [{"id": 10, "name": "STAFF"}]}
    data["r1"]["config"] = {"startup_config": R1}
    return canvas
