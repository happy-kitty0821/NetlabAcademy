/**
 * Keeping device configurations between runs of a lab.
 *
 * On Stop (and on Save while the lab runs) the workspace reads what every
 * device keeps and stores it in the node's data; Start sends it back.
 * Routers and switches keep their startup-config (what "write memory"
 * saved), the RSA key for SSH, SNMPv3 users (their keys arrive encrypted) and
 * the files in flash, plus a switch's VLANs and VTP settings and a router's
 * configuration register; a server keeps its services; a CUCM its phones, numbers and
 * trunks; the Internet cloud keeps its ISP addresses and
 * hosts; a generic switch or router its panel's settings; a PC keeps its
 * address, or that it used DHCP.  A hub keeps nothing.
 * Wipe resets the devices to factory settings.
 */

import type { DeviceNode, DeviceNodeData } from "./deviceTypes";
import type { DeviceKeptState } from "./simulation-api";

export function withKeptState(data: DeviceNodeData, kept: DeviceKeptState): DeviceNodeData {
  if (data.model !== "host") {
    return {
      ...data,
      config: {
        startup_config: kept.startup_config ?? null,
        ...(kept.vlans ? { vlans: kept.vlans } : {}),
        ...(kept.vtp ? { vtp: kept.vtp } : {}),
        ...(kept.config_register !== undefined ? { config_register: kept.config_register } : {}),
        ...(kept.generic ? { generic: kept.generic } : {}),
        ...(kept.rsa ? { rsa: kept.rsa } : {}),
        ...(kept.snmp_users ? { snmp_users: kept.snmp_users } : {}),
        ...(kept.flash ? { flash: kept.flash } : {}),
      },
    };
  }
  const next: DeviceNodeData = { ...data, dns: kept.dns ?? undefined, dhcp: kept.dhcp || undefined };
  // A DHCP address is not kept: the PC asks for one again at start.
  next.ip = kept.dhcp ? undefined : (kept.ip ?? undefined);
  next.gateway = kept.dhcp ? undefined : (kept.gateway ?? undefined);
  if (kept.services) next.config = { services: kept.services };
  if (kept.cucm) next.config = { cucm: kept.cucm };
  if (kept.cloud) next.config = { cloud: kept.cloud };
  // A PC's IPv6 settings (not the SLAAC address: it is learned again at start).
  if (kept.ipv6) {
    next.config = { ...(next.config ?? {}), ipv6: kept.ipv6 };
  } else if (next.config?.ipv6) {
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    const { ipv6, ...rest } = next.config;
    next.config = Object.keys(rest).length ? rest : undefined;
  }
  return next;
}

/** Wipe: the devices go back to factory settings (canvas addressing stays). */
export function withoutKeptState(nodes: DeviceNode[]): DeviceNode[] {
  return nodes.map((n) => {
    if (n.data.config === undefined && n.data.dhcp === undefined) return n;
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    const { config, dhcp, ...rest } = n.data;
    return { ...n, data: rest as DeviceNodeData };
  });
}

/** Lines of a saved startup-config (for the inspector). */
export function savedConfigLines(data: DeviceNodeData): number {
  const text = data.config?.startup_config;
  return text ? text.split("\n").filter((l) => l.trim() && !l.trim().startsWith("!")).length : 0;
}
