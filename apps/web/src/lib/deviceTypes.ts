/**
 * deviceTypes.ts
 * ──────────────
 * Shared device-model types used by the topology editor, the device
 * catalog, and the topology converter.
 *
 * Keeping these separate means the converter, the canvas nodes, and
 * the catalog panel all import from one place — no circular deps.
 */

import type { Node } from "@xyflow/react";

// ── Device catalog entry (defined by admin) ────────────────────────────────

export interface PortGroup {
  count: number;
  portType: 'FastEthernet' | 'GigabitEthernet' | 'TenGigabitEthernet' | 'Ethernet';
  prefix: string;        // e.g. 'Fa0/'
  startIndex: number;    // e.g. 1 (Catalyst access ports start at 1)
  speedMbps: number;
  stpCost: number;
  /** A one-port group's own name instead of prefix + number (an IP phone's "SW", "PC"). */
  name?: string;
}

export interface InterfaceTemplate extends PortGroup {
  /** Further port groups after the main one, e.g. a switch's Gi uplinks. */
  uplinks?: PortGroup[];
}

/**
 * Every port name a template provides, in cabling order: the main group
 * first, then each uplink group.  Must match the backend INTERFACE_CATALOG
 * (services/api/apps/labs/services/simulation_adapter.py).
 */
export function templatePortNames(t: InterfaceTemplate): string[] {
  const groups: PortGroup[] = [t, ...(t.uplinks ?? [])];
  return groups.flatMap((g) =>
    g.name ? [g.name] : Array.from({ length: g.count }, (_, i) => `${g.prefix}${g.startIndex + i}`),
  );
}

/** The port counts a hub comes in (the node's ``ports``; 8 unless chosen). */
export const HUB_PORTS = [4, 8, 16] as const;
export const GENERIC_IDS = ["generic-switch", "generic-router", "generic-hub"] as const;

/** A generic (vendor-neutral) device or the hub: a panel instead of a console. */
export function isGenericDevice(catalogId: string | undefined): boolean {
  return (GENERIC_IDS as readonly string[]).includes(catalogId ?? "");
}

/** The node's port template: a hub's has the port count chosen for it. */
export function nodeTemplate(entry: DeviceCatalogEntry | undefined, data: { ports?: number } | undefined):
  InterfaceTemplate | undefined {
  const t = entry?.interfaceTemplate;
  if (t && entry?.id === "generic-hub" && data?.ports && (HUB_PORTS as readonly number[]).includes(data.ports)) {
    return { ...t, count: data.ports };
  }
  return t;
}

export interface DeviceCatalogEntry {
  /** Unique key, e.g. "cisco-pc", "cisco-2960", "cisco-9300", "cisco-isr4331" */
  id: string;
  /** Display name shown in the palette */
  label: string;
  /** Friendly model identifier */
  modelName: string;
  /** Simulator model type */
  model: "host" | "switch" | "router";
  /** Icon identifier */
  icon: "pc" | "laptop" | "server" | "cucm" | "phone" | "cloud" | "switch-l2" | "switch-l3" | "router" | "hub";
  /** Whether the simulator supports this device type */
  simulated: boolean;
  /** Short description shown on hover */
  description: string;
  /** Interface template for topology generation (matches backend INTERFACE_CATALOG) */
  interfaceTemplate?: InterfaceTemplate;
}

// ── Flow node data ─────────────────────────────────────────────────────────

export interface DeviceNodeData extends Record<string, unknown> {
  hostname: string;
  model: "host" | "switch" | "router";
  catalogId: string;        // references DeviceCatalogEntry.id
  ip?: string;              // CIDR, e.g. "192.168.1.1/24" (hosts/routers)
  gateway?: string;
  /** A host's DNS server (dotted decimal). */
  dns?: string;
  /** A PC that got its address by DHCP: it asks again when the lab starts. */
  dhcp?: boolean;
  /** A hub's port count (4, 8 or 16). */
  ports?: number;
  /**
   * What the device kept from the last run (read on Stop and Save, sent on
   * Start): a router's or switch's startup-config ("write memory"), a
   * switch's VLANs and VTP settings, a router's configuration register, a
   * server's services, a CUCM's configuration, the Internet cloud's addresses
   * and hosts.
   * Wipe clears it.
   */
  config?: DeviceSavedState;
}

export interface DeviceSavedState {
  startup_config?: string | null;
  config_register?: number;
  vlans?: { id: number; name: string; shutdown: boolean; suspended: boolean }[];
  /** VTP lives in vlan.dat: a server's or client's is not in the startup-config. */
  vtp?: Record<string, unknown>;
  /** The RSA key pair SSH needs: saved by "write memory", but not in the startup-config. */
  rsa?: { modulus: number };
  /** SNMPv3 users; ``key``: their keys, encrypted by the API (only it can read them). */
  snmp_users?: { name: string; group: string; auth: string; priv: string; acl: string; key?: string }[];
  /** Files copied into flash: configurations with their text, IOS images by name and size. */
  flash?: { name: string; kind: string; size: number; text?: string }[];
  services?: Record<string, unknown>;
  cucm?: Record<string, unknown>;
  cloud?: CloudConfig;
  /** A generic switch's or router's panel settings (simulator_core.generic). */
  generic?: Record<string, unknown>;
  /** A PC's IPv6: a static address and gateway, or automatic (SLAAC). */
  ipv6?: HostIpv6Settings;
}

/** A PC's IPv6 settings: ``auto`` builds the address from router advertisements. */
export interface HostIpv6Settings {
  address: string | null;
  gateway: string | null;
  auto: boolean;
  /** Its IPv6 DNS server (asked after the IPv4 one). */
  dns?: string | null;
}

/** A host on the simulated Internet; ``dns``: it answers DNS queries too. */
export interface CloudHost {
  address: string;
  name: string;
  dns: boolean;
}

/** The Internet cloud: the ISP address of each port ("" for none) and the hosts beyond it. */
export interface CloudConfig {
  ports: { port: string; address: string }[];
  hosts: CloudHost[];
}

export type DeviceNode = Node<DeviceNodeData>;

// ── Built-in Cisco-style device catalog ───────────────────────────────────
// This is the default catalog used when no admin-defined catalog exists.
// An admin panel (future spec) will allow adding/editing entries.

export const DEFAULT_DEVICE_CATALOG: DeviceCatalogEntry[] = [
  {
    id: "cisco-pc",
    label: "PC",
    modelName: "End Device — PC",
    model: "host",
    icon: "pc",
    simulated: true,
    description: "Generic end-host PC. Supports IPv4, ARP, ICMP ping.",
    interfaceTemplate: {
      count: 1,
      portType: "Ethernet",
      prefix: "eth",
      startIndex: 0,
      speedMbps: 100,
      stpCost: 19,
    },
  },
  {
    id: "cisco-laptop",
    label: "Laptop",
    modelName: "End Device — Laptop",
    model: "host",
    icon: "laptop",
    simulated: true,
    description: "Wireless-capable end-host. Same simulation model as PC.",
    interfaceTemplate: {
      count: 1,
      portType: "Ethernet",
      prefix: "eth",
      startIndex: 0,
      speedMbps: 100,
      stpCost: 19,
    },
  },
  {
    id: "cisco-server",
    label: "Server",
    modelName: "Generic Server",
    model: "host",
    icon: "server",
    simulated: true,
    description: "Server end-host. Same simulation model as PC.",
    interfaceTemplate: {
      count: 1,
      portType: "Ethernet",
      prefix: "eth",
      startIndex: 0,
      speedMbps: 100,
      stpCost: 19,
    },
  },
  {
    id: "cisco-cucm",
    label: "CUCM",
    modelName: "Cisco Unified Communications Manager",
    model: "host",
    icon: "cucm",
    simulated: true,
    description: "Dedicated call server. IP phones register with it; set it up in CUCM Administration.",
    interfaceTemplate: {
      count: 1,
      portType: "Ethernet",
      prefix: "eth",
      startIndex: 0,
      speedMbps: 1000,
      stpCost: 4,
    },
  },
  {
    id: "internet-cloud",
    label: "Internet",
    modelName: "Simulated Internet (ISP)",
    model: "host",
    icon: "cloud",
    simulated: true,
    description: "A simulated ISP and the Internet beyond it: 8.8.8.8, 1.1.1.1, www.cisco.com and more answer pings, DNS and traceroute. Private addresses need NAT. Nothing leaves the lab.",
    interfaceTemplate: {
      count: 3,
      portType: "Ethernet",
      prefix: "eth",
      startIndex: 0,
      speedMbps: 1000,
      stpCost: 4,
    },
  },
  {
    id: "ip-phone",
    label: "IP Phone",
    modelName: "Cisco IP Phone 8841",
    model: "host",
    icon: "phone",
    simulated: true,
    description: "IP phone with a PC port. Takes its voice VLAN from the switch over CDP and its address by DHCP.",
    // SW: uplink to the switch; PC: a computer shares the phone's cable.
    interfaceTemplate: {
      count: 1,
      portType: "GigabitEthernet",
      prefix: "",
      name: "SW",
      startIndex: 1,
      speedMbps: 1000,
      stpCost: 4,
      uplinks: [
        { count: 1, portType: "GigabitEthernet", prefix: "", name: "PC", startIndex: 2, speedMbps: 1000, stpCost: 4 },
      ],
    },
  },
  {
    id: "cisco-2960",
    label: "2960 Switch",
    modelName: "Cisco Catalyst 2960",
    model: "switch",
    icon: "switch-l2",
    simulated: true,
    description: "Layer 2 Ethernet switch. Supports MAC learning and forwarding.",
    // Catalyst 2960-24TT: Fa0/1-0/24 access ports + Gi0/1-0/2 uplinks.
    interfaceTemplate: {
      count: 24,
      portType: "FastEthernet",
      prefix: "Fa0/",
      startIndex: 1,
      speedMbps: 100,
      stpCost: 19,
      uplinks: [
        {
          count: 2,
          portType: "GigabitEthernet",
          prefix: "Gi0/",
          startIndex: 1,
          speedMbps: 1000,
          stpCost: 4,
        },
      ],
    },
  },
  {
    id: "cisco-9300",
    label: "9300-48P Switch",
    modelName: "Cisco Catalyst 9300-48P",
    model: "switch",
    icon: "switch-l3",
    simulated: true,
    description: "Gigabit access switch with 10G uplinks: VLANs, trunks and port security, plus ip routing between SVIs and routed ports, static routes, DHCP server and relay.",
    // Catalyst 9300-48P: Gi1/0/1-48 + a C9300-NM-8X module, Te1/1/1-8.
    interfaceTemplate: {
      count: 48,
      portType: "GigabitEthernet",
      prefix: "Gi1/0/",
      startIndex: 1,
      speedMbps: 1000,
      stpCost: 4,
      uplinks: [
        {
          count: 8,
          portType: "TenGigabitEthernet",
          prefix: "Te1/1/",
          startIndex: 1,
          speedMbps: 10000,
          stpCost: 2,
        },
      ],
    },
  },
  {
    id: "cisco-9500",
    label: "9500 Multilayer",
    modelName: "Cisco Catalyst 9500",
    model: "switch",
    icon: "switch-l3",
    simulated: true,
    description: "Multilayer switch: VLANs and trunks, plus ip routing between SVIs and routed ports, static routes, DHCP server and relay.",
    // Catalyst 9500-16X: Te1/0/1-16 + an 8 x 10G network module, Te1/1/1-8.
    interfaceTemplate: {
      count: 16,
      portType: "TenGigabitEthernet",
      prefix: "Te1/0/",
      startIndex: 1,
      speedMbps: 10000,
      stpCost: 2,
      uplinks: [
        {
          count: 8,
          portType: "TenGigabitEthernet",
          prefix: "Te1/1/",
          startIndex: 1,
          speedMbps: 10000,
          stpCost: 2,
        },
      ],
    },
  },
  {
    id: "cisco-2911",
    label: "2911 Router",
    modelName: "Cisco 2911 Router",
    model: "router",
    icon: "router",
    simulated: true,
    description: "Layer 3 router. Supports static routing, ip route commands, show ip route.",
    interfaceTemplate: {
      count: 3,
      portType: "GigabitEthernet",
      prefix: "Gi0/",
      startIndex: 0,
      speedMbps: 1000,
      stpCost: 4,
    },
  },
  {
    id: "cisco-isr4331",
    label: "ISR 4331 Router",
    modelName: "Cisco ISR 4331",
    model: "router",
    icon: "router",
    simulated: true,
    description: "IOS-XE branch router: interfaces and subinterfaces, static routes, DHCP, call server (CME) and SIP trunks.",
    // ISR 4331: three onboard ports, Gi0/0/0-2.
    interfaceTemplate: {
      count: 3,
      portType: "GigabitEthernet",
      prefix: "Gi0/0/",
      startIndex: 0,
      speedMbps: 1000,
      stpCost: 4,
    },
  },
  {
    id: "cisco-asr1001x",
    label: "ASR 1001-X Router",
    modelName: "Cisco ASR 1001-X",
    model: "router",
    icon: "router",
    simulated: true,
    description: "IOS-XE WAN edge router with six 1G and two 10G ports: interfaces and subinterfaces, static routes, DHCP and SIP trunks (no CME).",
    // ASR 1001-X: Gi0/0/0-5 and Te0/0/0-1.
    interfaceTemplate: {
      count: 6,
      portType: "GigabitEthernet",
      prefix: "Gi0/0/",
      startIndex: 0,
      speedMbps: 1000,
      stpCost: 4,
      uplinks: [
        {
          count: 2,
          portType: "TenGigabitEthernet",
          prefix: "Te0/0/",
          startIndex: 0,
          speedMbps: 10000,
          stpCost: 2,
        },
      ],
    },
  },
  // Vendor-neutral devices: configured from a panel, not a console.
  {
    id: "generic-switch",
    label: "Generic Switch",
    modelName: "Generic Managed Switch",
    model: "switch",
    icon: "switch-l2",
    simulated: true,
    description: "Vendor-neutral managed switch with 24 gigabit ports, set up from a panel: VLANs, trunks, link aggregation (LACP), rapid spanning tree, LLDP, port mirroring, port security, management address and routing.",
    interfaceTemplate: {
      count: 24,
      portType: "Ethernet",
      prefix: "ethernet",
      startIndex: 1,
      speedMbps: 1000,
      stpCost: 4,
    },
  },
  {
    id: "generic-router",
    label: "Generic Router",
    modelName: "Generic Router",
    model: "router",
    icon: "router",
    simulated: true,
    description: "Vendor-neutral router with ports ethernet1-3, set up from a panel: addresses or DHCP client, static routes, DHCP server, NAT and port forwarding, OSPF and firewall rules.",
    interfaceTemplate: {
      count: 3,
      portType: "Ethernet",
      prefix: "ethernet",
      startIndex: 1,
      speedMbps: 1000,
      stpCost: 4,
    },
  },
  {
    id: "generic-hub",
    label: "Hub",
    modelName: "Ethernet Hub",
    model: "host",
    icon: "hub",
    simulated: true,
    description: "Repeats every frame out of every other port: every device on it sees all the traffic. 4, 8 or 16 ports; no settings.",
    interfaceTemplate: {
      count: 8,
      portType: "Ethernet",
      prefix: "ethernet",
      startIndex: 1,
      speedMbps: 100,
      stpCost: 19,
    },
  },
];
