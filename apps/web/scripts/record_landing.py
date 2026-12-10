"""
Records what the landing page plays back, from the real simulator.

    services/venv/Scripts/python.exe apps/web/scripts/record_landing.py

Writes apps/web/src/components/landing/recorded.json:

- reroute: an OSPF network of four routers with every combination of its
  five cables cut: the path a ping takes, and the log lines of each cut and
  repair;
- journey: the headers of one ping from a VLAN, over a trunk and through
  PAT, to 8.8.8.8 and back, on every cable;
- consoles: configuration and show output for a few topics.

Run it again after changing the simulator's output.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "simulator-core"))

from simulator_core.addresses import MACAddress  # noqa: E402
from simulator_core.cli import CLISession  # noqa: E402
from simulator_core.simulation import Simulation  # noqa: E402
from simulator_core.topology import Device, Interface, Link, Topology  # noqa: E402
from simulator_core.types import DeviceModel  # noqa: E402

OUT = ROOT / "apps" / "web" / "src" / "components" / "landing" / "recorded.json"


def build(links, routers=(), switches=(), hosts=(), cloud=False) -> Simulation:
    rng = random.Random(7)
    topo = Topology()

    def add(name, model, ports, **attrs):
        d = Device(id=name, model=model, hostname=name.upper())
        for k, v in attrs.items():
            setattr(d, k, v)
        for p in ports:
            d.add_interface(Interface(name=p, mac=MACAddress.generate(rng)))
        topo.add_device(d)
        return d

    for name in routers:
        add(name, DeviceModel.ROUTER, [f"Gi0/{n}" for n in range(4)], supports_svi=True, supports_l3_routing=True)
    for name in switches:
        add(name, DeviceModel.SWITCH, [f"Fa0/{n}" for n in range(1, 9)] + ["Gi0/1", "Gi0/2"])
    for name, ip, gateway in hosts:
        eth = add(name, DeviceModel.HOST, ["eth0"]).interfaces["eth0"]
        if ip:
            eth.set_ip(ip)
            eth.set_gateway(gateway)
    if cloud:
        add("internet", DeviceModel.HOST, ["eth0", "eth1", "eth2"], is_cloud=True)
    for a, b in links:
        end_a, end_b = tuple(a.split(":")), tuple(b.split(":"))
        topo.add_link(Link(id=f"{end_a[0]}-{end_b[0]}", endpoint_a=end_a, endpoint_b=end_b))
    return Simulation(topo, seed=7)


def run(sim, device, *lines) -> list[str]:
    s = CLISession(device_id=device, simulation=sim)
    s.execute("enable")
    return [s.execute(line) for line in lines]


def conf(sim, device, *lines):
    for line, out in zip(lines, run(sim, device, "configure terminal", *lines)[1:]):
        if out.strip().startswith("%") and "Warning" not in out:
            raise SystemExit(f"{device}: {line}: {out}")


# ── Reroute ─────────────────────────────────────────────────────────────

CABLES = [("r1", "r2", 10), ("r2", "r4", 10), ("r1", "r3", 20), ("r3", "r4", 10), ("r2", "r3", 5)]
PORT = {("r1", "r2"): "Gi0/1", ("r1", "r3"): "Gi0/2", ("r2", "r1"): "Gi0/1", ("r2", "r4"): "Gi0/2",
        ("r2", "r3"): "Gi0/3", ("r3", "r1"): "Gi0/1", ("r3", "r4"): "Gi0/2", ("r3", "r2"): "Gi0/3",
        ("r4", "r2"): "Gi0/1", ("r4", "r3"): "Gi0/2"}


def ospf_lab() -> Simulation:
    sim = build([("pc1:eth0", "r1:Gi0/0"), *((f"{a}:{PORT[a, b]}", f"{b}:{PORT[b, a]}") for a, b, _ in CABLES),
                 ("r4:Gi0/0", "pc2:eth0")],
                routers=["r1", "r2", "r3", "r4"],
                hosts=[("pc1", "10.1.0.10/24", "10.1.0.1"), ("pc2", "10.4.0.10/24", "10.4.0.1")])
    for r in ("r1", "r2", "r3", "r4"):
        n = r[1]
        conf(sim, r, "interface loopback0", f"ip address {n}.{n}.{n}.{n} 255.255.255.255")
    for r, net in (("r1", "10.1.0"), ("r4", "10.4.0")):
        conf(sim, r, "interface gi0/0", f"ip address {net}.1 255.255.255.0", "no shutdown")
    for a, b, cost in CABLES:
        for me, peer, host in ((a, b, 1), (b, a, 2)):
            conf(sim, me, f"interface {PORT[me, peer]}", f"ip address 10.0.{a[1]}{b[1]}.{host} 255.255.255.252",
                 "ip ospf network point-to-point", f"ip ospf cost {cost}", "no shutdown")
    for r in ("r1", "r2", "r3", "r4"):
        conf(sim, r, "router ospf 1", "network 0.0.0.0 255.255.255.255 area 0")
    sim.advance_time(60)
    return sim


def one_echo(sim, since) -> list:
    """The transmissions of the first echo after trace index *since*, there and back."""
    hops, sequence = [], None
    for e in sim.trace_since(since)[0]:
        packet = getattr(getattr(e, "frame", None), "payload", None)
        if type(e).__name__ != "FrameTransmit" or getattr(packet, "protocol", None) != 1:
            continue
        sequence = packet.payload.sequence if sequence is None else sequence
        if packet.payload.sequence == sequence:
            hops.append(e)
    return hops


def echo_path(sim) -> list[str] | None:
    """Devices an echo request crosses once ARP is done, or None if it is lost."""
    run(sim, "pc1", "ping 10.4.0.10")
    before = sim.trace_total
    out = run(sim, "pc1", "ping 10.4.0.10")[0]
    if "Lost = 0" not in out and "(5/5)" not in out:
        return None
    path = [e.device_id for e in one_echo(sim, before) if str(e.frame.payload.dst) == "10.4.0.10"]
    return [*path, "pc2"]


def new_logs(sim, seq) -> list[dict]:
    return [{"device": e.hostname, "text": f"%{e.facility}-{e.severity}-{e.mnemonic}: {e.message}"}
            for e in sim.syslog_since(seq)]


def reroute() -> dict:
    links = [f"{a}-{b}" for a, b, _ in CABLES]
    paths = {}
    for mask in range(2 ** len(links)):
        sim = ospf_lab()
        for i, link in enumerate(links):
            if mask >> i & 1:
                sim.remove_link(link)
        sim.advance_time(60)
        paths[str(mask)] = echo_path(sim)
    logs = {}
    for link in links:
        sim = ospf_lab()
        cable = next(l for l in sim.topology.links if l.id == link)
        seq = sim.syslog_last_seq
        sim.remove_link(link)
        sim.advance_time(15)
        cut = new_logs(sim, seq)
        seq = sim.syslog_last_seq
        sim.add_link(cable)
        sim.advance_time(30)
        logs[link] = {"cut": cut, "repair": new_logs(sim, seq)}
    return {"cables": [{"id": f"{a}-{b}", "a": a, "b": b, "cost": c} for a, b, c in CABLES],
            "paths": paths, "logs": logs}


# ── Journey ─────────────────────────────────────────────────────────────

def nat_lab() -> Simulation:
    """PC1 (VLAN 10) - SW1 - trunk - R1 (router on a stick, PAT, DHCP from the ISP) - Internet."""
    sim = build([("pc1:eth0", "sw1:Fa0/1"), ("sw1:Gi0/1", "r1:Gi0/0"), ("r1:Gi0/1", "internet:eth0"),
                 ("pc2:eth0", "sw1:Fa0/2")],
                routers=["r1"], switches=["sw1"], cloud=True,
                hosts=[("pc1", "192.168.10.10/24", "192.168.10.1"), ("pc2", "192.168.10.11/24", "192.168.10.1")])
    conf(sim, "sw1", "vlan 10", "name STAFF", "interface range fa0/1 - 2", "switchport mode access",
         "switchport access vlan 10", "interface gi0/1", "switchport mode trunk")
    conf(sim, "r1", "interface gi0/0", "no shutdown", "interface gi0/0.10", "encapsulation dot1q 10",
         "ip address 192.168.10.1 255.255.255.0", "ip nat inside",
         "interface gi0/1", "ip address dhcp", "ip nat outside", "no shutdown", "exit",
         "access-list 1 permit 192.168.10.0 0.0.0.255",
         "ip nat inside source list 1 interface gi0/1 overload")
    sim.advance_time(60)
    return sim


def journey() -> list[dict]:
    sim = nat_lab()
    run(sim, "pc1", "ping 8.8.8.8")
    before = sim.trace_total
    run(sim, "pc1", "ping 8.8.8.8")
    hops = []
    for e in one_echo(sim, before):
        packet = e.frame.payload
        hops.append({"from": e.device_id, "port": e.interface_name, "srcMac": str(e.frame.src_mac),
                     "dstMac": str(e.frame.dst_mac), "vlan": e.frame.vlan_tag, "src": str(packet.src),
                     "dst": str(packet.dst), "ttl": packet.ttl,
                     "icmp": "echo request" if packet.payload.type == 8 else "echo reply"})
    return hops


# ── Consoles ────────────────────────────────────────────────────────────

def console(sim, device, config, *shows) -> list[dict]:
    """The session as a learner sees it: prompt, command and output per line."""
    s = CLISession(device_id=device, simulation=sim)
    s.execute("enable")
    lines = []

    def do(line):
        prompt = s.prompt()
        out = s.execute(line)
        lines.append({"prompt": prompt, "input": line, "output": out.strip("\n")})

    if config:
        do("configure terminal")
        for line in config:
            do(line)
        do("end")
        sim.advance_time(60)
    for line in shows:
        do(line)
    return lines


def consoles() -> dict:
    out = {}

    def switches(links):
        sim = build(links, switches=["sw1", "sw2", "sw3"])
        for sw in ("sw1", "sw2", "sw3"):
            conf(sim, sw, "vlan 10", "name STAFF", "vlan 20", "name VOICE")
        return sim

    sim = switches([("sw1:Gi0/1", "sw2:Gi0/1"), ("sw2:Gi0/2", "sw3:Gi0/2"), ("sw1:Gi0/2", "sw3:Gi0/1")])
    for sw in ("sw1", "sw2", "sw3"):
        conf(sim, sw, "interface range gi0/1 - 2", "switchport mode trunk")
    conf(sim, "sw1", "spanning-tree vlan 10 root primary")
    sim.advance_time(60)
    out["vlans"] = console(sim, "sw1", ["interface range fa0/1 - 4", "switchport mode access",
                                        "switchport access vlan 10", "switchport voice vlan 20"],
                           "show vlan brief | exclude unsup", "show interfaces trunk")
    out["stp"] = console(sim, "sw3", ["spanning-tree mode rapid-pvst"], "show spanning-tree vlan 10")

    sim = switches([("sw1:Gi0/1", "sw2:Gi0/1")])
    sim.add_link(Link(id="second", endpoint_a=("sw1", "Gi0/2"), endpoint_b=("sw2", "Gi0/2")))
    conf(sim, "sw2", "interface range gi0/1 - 2", "channel-group 1 mode passive")
    out["etherchannel"] = console(sim, "sw1", ["interface range gi0/1 - 2", "channel-group 1 mode active"],
                                  "show etherchannel summary | begin Group")

    sim = ospf_lab()
    out["ospf"] = console(sim, "r2", ["interface gi0/3", "ip ospf cost 5"], "show ip ospf neighbor",
                          "show ip route ospf | begin Gateway")

    sim = nat_lab()
    run(sim, "pc1", "ping 8.8.8.8")
    run(sim, "pc2", "ping 1.1.1.1")
    out["nat"] = console(sim, "r1", [], "show running-config | include nat", "show ip nat translations")

    sim = nat_lab()
    lines = ["ip access-list extended STAFF-OUT", "deny icmp any host 8.8.8.8", "permit ip any any",
             "interface gi0/0.10", "ip access-group STAFF-OUT in"]
    out["acl"] = console(sim, "r1", lines)
    run(sim, "pc1", "ping 8.8.8.8")
    run(sim, "pc1", "ping 1.1.1.1")
    out["acl"] += console(sim, "r1", [], "show access-lists")
    return out


if __name__ == "__main__":
    data = {"reroute": reroute(), "journey": journey(), "consoles": consoles()}
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size:,} bytes")
