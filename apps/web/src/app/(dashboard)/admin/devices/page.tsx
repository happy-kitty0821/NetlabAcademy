"use client";

/**
 * /admin/devices — the device types students can place in a lab: their
 * ports (from the device catalog) and what the simulator supports on them.
 */

import { useState } from "react";
import { CheckCircle2, ChevronRight, CircleDashed } from "lucide-react";
import { Card } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { DeviceTile, type DeviceKind } from "@/components/labs/FlowNodes";
import { DEFAULT_DEVICE_CATALOG, type DeviceCatalogEntry, type PortGroup } from "@/lib/deviceTypes";

/** What the simulator models for each device type ("planned" = on the roadmap). */
const CAPABILITIES: Record<string, { supported: string[]; planned: string[] }> = {
  "cisco-2960": {
    supported: [
      "VLANs and 802.1Q trunks", "DTP", "Per-VLAN spanning tree (PVST+, Rapid PVST+)",
      "BPDU guard, root guard, loop guard", "Spanning-tree timers (listening, learning)",
      "EtherChannel (LACP, PAgP, static)",
      "Port security", "DHCP snooping", "Dynamic ARP inspection", "Err-disable recovery",
      "MAC address table", "Management SVI", "CDP", "LLDP", "Syslog to a server (logging host)",
      "Speed / duplex negotiation and mismatches", "Voice VLAN (switchport voice vlan)",
      "VTP (versions 1 and 2)", "Storm control", "SPAN (local port mirroring)",
      "Traceroute", "CDP voice VLAN for IP phones",
    ],
    planned: ["MST"],
  },
  "cisco-9500": {
    supported: [
      "Everything the 2960 switches: VLANs, trunks, Rapid PVST+, EtherChannel, port security, CDP, LLDP",
      "16 x 10G ports (Te1/0/1-16) and an 8 x 10G network module (Te1/1/1-8)",
      "ip routing: routes between SVIs (inter-VLAN routing)",
      "Static and default routes (ip route), show ip route",
      "Ping and traceroute through the switch (ICMP time exceeded, unreachable)",
      "Shows as C9500-16X with R S I capabilities in CDP",
      "Routed ports (no switchport, ip address on the port, show vlan internal usage)",
      "DHCP relay on SVIs and routed ports (ip helper-address)",
      "DHCP server (ip dhcp pool, excluded-address, option 150, show ip dhcp binding)",
    ],
    planned: ["Routed port-channels", "OSPF"],
  },
  "cisco-9300": {
    supported: [
      "Everything the 9500 does: VLANs, trunks, Rapid PVST+, EtherChannel, port security, ip routing, routed ports, DHCP server and relay",
      "48 x 1G access ports (Gi1/0/1-48) and an 8 x 10G network module (Te1/1/1-8)",
      "IP phones with a voice VLAN on the access ports",
      "Shows as C9300-48P in CDP, IOS-XE show version",
    ],
    planned: ["PoE power budget (show power inline)", "Switch stacking", "OSPF"],
  },
  "cisco-isr4331": {
    supported: [
      "Everything the 2911 does: subinterfaces, static routes, DHCP, CME call server, SIP trunks",
      "Three onboard gigabit ports (Gi0/0/0-2)",
      "IOS-XE show version, bootflash:, ROM monitor password recovery",
    ],
    planned: ["OSPF", "NAT", "Access lists"],
  },
  "cisco-asr1001x": {
    supported: [
      "Subinterfaces, static routes, DHCP server and relay, CDP, LLDP",
      "Six 1G (Gi0/0/0-5) and two 10G (Te0/0/0-1) ports",
      "SIP trunks (dial-peer voice, voice service voip); no CME, as on the real router",
      "IOS-XE show version, bootflash:, ROM monitor password recovery",
    ],
    planned: ["OSPF", "BGP", "NAT", "Access lists"],
  },
  "cisco-2911": {
    supported: [
      "Interfaces and subinterfaces (router-on-a-stick)", "Connected and static routes",
      "ARP", "ICMP ping", "DHCP server and relay (ip helper-address)", "CDP", "LLDP",
      "Syslog to a server (logging host, logging trap)", "Traceroute",
      "Call server for IP phones (telephony-service, ephone-dn, ephone)", "DHCP option 150 (TFTP server)",
      "SIP trunks between call servers (dial-peer voice, voice service voip)",
    ],
    planned: ["OSPF", "NAT", "Access lists", "Voicemail and hunt groups"],
  },
  "cisco-server": {
    supported: [
      "IPv4 address and default gateway", "ARP", "ICMP ping",
      "DHCP server (local and relayed, pools with start address and max users)",
      "DNS server (A records)", "Syslog server", "tracert",
    ],
    planned: ["TFTP (configuration backup)", "NTP"],
  },
  "cisco-cucm": {
    supported: [
      "Call server for IP phones (TFTP answer for option 150, Skinny registration, keepalives)",
      "Auto-registration with a directory number range", "Phones by MAC (SEP name) with a line each",
      "Directory numbers with display names", "Calls between its phones",
      "SIP trunks with route patterns (X, !) to CME routers or another CUCM",
      "CUCM Administration panel: registrations, active calls, phone reset",
    ],
    planned: ["Hunt groups and call pickup", "Voicemail", "Device pools and partitions"],
  },
  "internet-cloud": {
    supported: [
      "ISP gateway on each port, with an address you can set (203.0.113.1/24, 198.51.100.1/24 and 192.0.2.1/24 at first)",
      "Internet hosts you can set answer ping (8.8.8.8, 1.1.1.1, www.example.com, www.cisco.com... at first)",
      "Public DNS resolvers answer names of those hosts", "Traceroute through the ISP edge and core",
      "Drops private source addresses: the lab needs NAT", "Routes between sites on different ports",
    ],
    planned: ["Real Internet access through a gateway (ping and DNS)"],
  },
  host: {
    supported: [
      "IPv4 address and default gateway", "ipconfig", "DHCP client (ipconfig /renew)",
      "DNS client (nslookup, ping by name)", "ARP", "ICMP ping", "tracert",
    ],
    planned: [],
  },
  "ip-phone": {
    supported: [
      "Voice VLAN from the switch over CDP", "Tags its own traffic (802.1Q, or 802.1p with dot1p)",
      "PC port: the computer stays untagged in the data VLAN", "DHCP client, retries until it has an address",
      "Shows in show cdp neighbors (H P M) and show lldp neighbors (T)", "Status screen and ping in the console",
      "Registers with a router call server (TFTP from option 150, Skinny, keepalives)",
      "Phone screen with keypad, soft keys and handset: dial, answer, decline, redial",
      "Voice (RTP) sent straight to the other phone, counted on the screen",
      "Calls phones on another router's call server over a SIP trunk",
    ],
    planned: ["Power over Ethernet", "QoS trust (mls qos trust device cisco-phone)", "Hold, transfer and conference"],
  },
};

function capabilitiesFor(device: DeviceCatalogEntry) {
  return CAPABILITIES[device.id] ?? (device.model === "host" ? CAPABILITIES.host : { supported: [], planned: [] });
}

function portRange(g: PortGroup): string {
  if (g.name) return g.name;
  const first = `${g.prefix}${g.startIndex}`;
  return g.count === 1 ? first : `${first} – ${g.prefix}${g.startIndex + g.count - 1}`;
}

function speedLabel(mbps: number): string {
  return mbps >= 1000 ? `${mbps / 1000} Gb/s` : `${mbps} Mb/s`;
}

export default function DevicesPage() {
  const [expanded, setExpanded] = useState<string | null>(null);
  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-fg">Device catalog</h1>
        <p className="mt-1 text-sm text-fg-muted">
          The device types students can place in a lab. Select one to see its ports and what the simulator supports.
        </p>
      </div>
      <div className="space-y-3">
        {DEFAULT_DEVICE_CATALOG.map((device) => (
          <DeviceCard key={device.id} device={device} expanded={expanded === device.id}
            onToggle={() => setExpanded(expanded === device.id ? null : device.id)} />
        ))}
      </div>
    </div>
  );
}

function DeviceCard({ device, expanded, onToggle }: {
  device: DeviceCatalogEntry; expanded: boolean; onToggle: () => void;
}) {
  const t = device.interfaceTemplate;
  const groups: PortGroup[] = t ? [t, ...(t.uplinks ?? [])] : [];
  const total = groups.reduce((n, g) => n + g.count, 0);
  const caps = capabilitiesFor(device);
  const panelId = `device-${device.id}`;

  return (
    <Card>
      <button onClick={onToggle} aria-expanded={expanded} aria-controls={panelId}
        className="flex w-full items-center gap-4 rounded-t-lg p-4 text-left transition-colors hover:bg-surface">
        <DeviceTile kind={device.icon as DeviceKind} size={40} />
        <div className="min-w-0 flex-1">
          <div className="mb-0.5 flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-fg">{device.label}</span>
            {device.simulated
              ? <Badge variant="success">Simulated</Badge>
              : <Badge variant="warning">Coming soon</Badge>}
          </div>
          <p className="font-mono text-xs text-fg-subtle">{device.modelName}</p>
        </div>
        {total > 0 && (
          <span className="hidden font-mono text-[11px] text-fg-muted sm:block">
            {total} {total === 1 ? "port" : "ports"}
          </span>
        )}
        <ChevronRight size={16} aria-hidden="true"
          className={"shrink-0 text-fg-subtle transition-transform " + (expanded ? "rotate-90" : "")} />
      </button>

      {expanded && (
        <div id={panelId} className="space-y-4 border-t border-line p-4">
          <p className="text-xs leading-relaxed text-fg-muted">{device.description}</p>

          {groups.length > 0 && (
            <section>
              <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-widest text-fg-subtle">Ports</h3>
              <table className="w-full font-mono text-[11px]">
                <thead>
                  <tr className="border-b border-line text-left text-[10px] text-fg-subtle">
                    <th className="py-1 pr-2 font-medium">Interfaces</th>
                    <th className="py-1 pr-2 font-medium">Type</th>
                    <th className="py-1 pr-2 font-medium">Speed</th>
                    <th className="py-1 font-medium">STP cost</th>
                  </tr>
                </thead>
                <tbody>
                  {groups.map((g) => (
                    <tr key={g.prefix + g.startIndex} className="border-b border-surface last:border-0">
                      <td className="py-1.5 pr-2 text-fg">{portRange(g)}</td>
                      <td className="py-1.5 pr-2 text-fg-muted">{g.count} × {g.portType}</td>
                      <td className="py-1.5 pr-2 text-fg-muted">{speedLabel(g.speedMbps)}</td>
                      <td className="py-1.5 text-fg-muted">{g.stpCost}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}

          {(caps.supported.length > 0 || caps.planned.length > 0) && (
            <section>
              <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-widest text-fg-subtle">Simulator support</h3>
              <ul className="flex flex-wrap gap-2">
                {caps.supported.map((c) => (
                  <li key={c} className="flex items-center gap-1.5 rounded border border-ok/25 bg-ok/5 px-2 py-1 text-[11px] text-ok">
                    <CheckCircle2 size={11} aria-hidden="true" /> {c}
                  </li>
                ))}
                {caps.planned.map((c) => (
                  <li key={c} className="flex items-center gap-1.5 rounded border border-line px-2 py-1 text-[11px] text-fg-subtle">
                    <CircleDashed size={11} aria-hidden="true" /> {c} <span className="sr-only">(planned)</span>
                  </li>
                ))}
              </ul>
              {caps.planned.length > 0 && (
                <p className="mt-2 text-[11px] text-fg-subtle">Dashed items are planned.</p>
              )}
            </section>
          )}
        </div>
      )}
    </Card>
  );
}
