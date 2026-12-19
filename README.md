<div align="center">

# NetLab Academy

**A browser-based networking lab for CCNA, CCNP Enterprise and CCNP Service Provider learners.**<br/>
Build topologies on a CML-style canvas, start them, and configure switches,
routers and PCs from an IOS-style console, all in the browser.

<br/>

![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.1-092E20?style=flat-square&logo=django&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-19-149ECA?style=flat-square&logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?style=flat-square&logo=typescript&logoColor=white)
<!-- LOC-BADGE:START -->
![Lines of code](https://img.shields.io/badge/lines_of_code-118.0k-0969da?style=flat-square)
<!-- LOC-BADGE:END -->
[![Lines of code workflow](https://github.com/happy-kitty0821/NetlabAcademy/actions/workflows/lines-of-code.yml/badge.svg)](https://github.com/happy-kitty0821/NetlabAcademy/actions/workflows/lines-of-code.yml)

[Features](#features) &nbsp;·&nbsp;
[Architecture](#architecture) &nbsp;·&nbsp;
[Getting started](#getting-started) &nbsp;·&nbsp;
[Testing](#testing) &nbsp;·&nbsp;
[Lines of code](#lines-of-code) &nbsp;·&nbsp;
[Status](#project-status)

</div>

> [!NOTE]
> NetLab Academy is an independent educational project and is not affiliated
> with Cisco Systems. The simulator is an original software model of network
> behaviour. It does not run Cisco IOS and is not Cisco Packet Tracer or
> Cisco Modeling Labs.

---

## Features

### Lab workspace

| | |
| :-- | :-- |
| **Canvas** | CML-style workbench: drag devices from the palette, link them, move them around. Devices are icon tiles with a stopped/started badge. |
| **Links** | Drag from a device's connector to another device, then pick the exact port at each end (`Fa0/1`, `Gi0/0`, `eth0`). Parallel cables are drawn side by side. |
| **Run the lab** | Start, stop and wipe the simulation. Links can be added or removed while the lab runs, and ports come up or go down live. |
| **Consoles** | One terminal tab per device, with `?` help, tab completion and IOS-style errors. |
| **Lab log & packet capture** | Syslog from every device (`%LINK-3-UPDOWN`, `%LINEPROTO-5-UPDOWN`, `%CDP-4-NATIVE_VLAN_MISMATCH`, repeated every CDP interval while it lasts, ...) and a Wireshark-style packet capture of the lab's traffic: capture on every interface or on one link (Capture on this link in the link inspector), a packet list (No., Time, Interface, Source, Destination, Protocol, Length, Info) with drops in red and their reason, display filters in Wireshark's syntax (`icmp`, `ip.addr == 10.0.0.0/24`, `tcp.port in {22 23}`, `dns.qry.name contains "lab"`, `and` / `or` / `not`), each packet decoded layer by layer with Wireshark's field names (Ethernet, 802.1Q, LLC, ARP, IPv4/IPv6, ICMP/ICMPv6 and ND, UDP, TCP, STP/RSTP, CDP, DHCP, DNS, OSPF/OSPFv3, HSRP/VRRP/GLBP, Telnet, SSH, TACACS+, RADIUS, FTP, TFTP, HTTP, TLS, SNMP, NTP, Syslog, SIP, SCCP, RTP) and Apply as filter, receptions and table updates as device events, and Download as text (Wireshark's "Export Packet Dissections"). Passwords, keys and file contents are never shown: Telnet and FTP say their password travels in clear text, SSH and TACACS+ bodies show as encrypted. Lengths are those of the real frames; there are no real packet bytes, so no hex view or .pcap export. |
| **Saved labs** | Save, open and manage labs per user, as tiles or a list. |

### Network simulator

| Area | What is modelled |
| :-- | :-- |
| **Devices** | Catalyst 2960 switch, Catalyst 9300-48P access switch (48 x 1G, 8 x 10G uplinks, `ip routing` between SVIs), Catalyst 9500 multilayer switch (24 x 10G), ISR 2911 router, ISR 4331 router (3 x 1G, IOS XE), ASR 1001-X router (6 x 1G, 2 x 10G, IOS XE), PCs, laptops, servers, a CUCM call server and IP phones (voice VLAN from CDP, a PC port, DHCP; a phone screen and keypad to make calls), plus vendor-neutral generic devices (below) |
| **Generic devices** | A generic switch (24 x 1G, `ethernet1`-`ethernet24`), a generic router (`ethernet1`-`ethernet3`) and a hub (4, 8 or 16 ports), for labs that aren't about one vendor. They have no console: a settings panel edits a draft that Apply sends as a whole, and a Status tab shows live tables. The switch: ports (on/off, description, access or trunk with native and allowed VLANs, edge, spanning-tree cost), VLANs, link aggregation (802.1AX LACP active/passive or static), rapid spanning tree (802.1w, bridge priority) and LLDP (802.1AB), port mirroring and port security, a management address or routing between VLANs with static routes; its status lists ports, bundles, spanning trees, MAC addresses, LLDP neighbours and routes. The router: interfaces (fixed address or DHCP client, NAT inside/outside), static routes, a DHCP server per port, masquerade (PAT) and port forwarding, OSPF (router ID, areas, passive ports, default route) and firewall rules per port and direction, top to bottom with a default; its status lists interfaces, routes, ARP, DHCP leases, NAT translations, OSPF and LLDP neighbours. Applying keeps the links up, and the lab keeps the settings. The hub repeats every frame out of every other port (spanning tree doesn't see through it, so a loop through a hub floods). Hubs cabled in a loop (a ring, or two hubs joined by two cables) are a broadcast storm: traffic through them fails, the trace shows each frame dropped by the storm, the hub's status names the loop, and removing a cable ends it. Automatic assignment checks run `show` commands on them as on IOS |
| **Layer 2** | Ethernet, MAC learning, ARP, ICMP (`ping`), CDP neighbours |
| **VLANs** | VLAN database, access ports, 802.1Q trunks, allowed lists, native VLAN, DTP (ports start as `dynamic auto` as on a real Catalyst, so a `trunk` on one side is enough; `desirable`, `nonegotiate`, on port-channels too, no trunk across a VTP domain mismatch, `show dtp`), inactive ports for deleted VLANs |
| **Spanning tree** | Per-VLAN PVST+ / Rapid-PVST+, `root primary` / `secondary`, priority, port cost and port priority, PortFast, BPDU guard, VLAN ranges (`spanning-tree vlan 1-100 ...`) |
| **Layer 3** | Router interfaces and subinterfaces (router-on-a-stick), connected and static routes, switch SVIs, default gateways. Router ports take their address by DHCP (`ip address dhcp`: renewed, kept with the lab, with a default route of distance 254 from the lease), and /31 point-to-point links work on routers, switches, PCs and the Internet cloud. A PC or Server on DHCP that gets no answer gives itself a 169.254.x.x address (APIPA: checked with an ARP probe, no gateway) and keeps asking, after 4, 8, 16 and 32 seconds and then every five minutes of lab time. `ping` and `traceroute` take names from `ip host` or the `ip name-server` / DHCP-learned DNS servers (`show hosts`). The Catalyst 9300 and 9500 route between their SVIs with `ip routing` (inter-VLAN routing), have routed ports (`no switchport`), relays DHCP from SVIs and routed ports (`ip helper-address`) or serves it itself (`ip dhcp pool`), takes static and default routes and answers traceroute (`show ip route`) |
| **OSPF** | OSPFv2 on the routers and on the Catalyst 9300 / 9500 (SVIs and routed ports). `router ospf` with `network ... area`, `ip ospf <pid> area` on interfaces, `router-id`, passive interfaces, cost and `auto-cost reference-bandwidth`, hello / dead timers, priority, `ip ospf network point-to-point`, plain and MD5 authentication, multi-area with ABRs (O IA), stub and totally stubby areas, `redistribute connected` / `static` (E1 / E2), `default-information originate` and equal-cost paths. NSSA and totally NSSA (type 7, O N1 / N2, translation to type 5 by the highest router ID ABR, `default-information-originate`, `no-redistribution`), `area range` and `summary-address` with Null0 discard routes (`discard-route`, `compatible rfc1583`), virtual links (unicast hellos routed through the transit area, `show ip ospf virtual-links`), `distribute-list` in (per interface) and out (connected / static) and `area filter-list` with access lists or prefix lists (`ip prefix-list` with `ge` / `le`, `show ip prefix-list [detail]`). Interface `mtu` and `ip mtu`: a mismatch leaves neighbours in EXSTART / EXCHANGE until "Too many retransmissions", unless `ip ospf mtu-ignore`. Static routes to Null0. Hellos are real packets to 224.0.0.5 in the trace; neighbours go INIT, 2WAY, EXSTART, EXCHANGE and FULL with a DR / BDR election, dead timers and `%OSPF-5-ADJCHG` logs; mismatched areas, timers, subnets, authentication, stub / NSSA flags and duplicate router IDs keep neighbours down as on IOS (`show ip ospf`, `neighbor [detail]`, `interface [brief]`, `database [nssa-external]`, `show ip protocols`, `clear ip ospf process`). Not yet: forwarding addresses, route-maps, max-metric. OSPFv3 has the same features (see IPv6) |
| **IPv6** | Addresses on router ports, subinterfaces, SVIs and routed ports (`ipv6 address ... [eui-64 \| link-local \| autoconfig]`, `ipv6 enable`) and on PCs (static, or SLAAC from router advertisements); neighbour discovery (NS / NA, RS / RA, duplicate address detection) in the trace; `ping`, `traceroute` and `tracert`. `ipv6 unicast-routing`, static routes (recursive, exit-interface, link-local next hops, floating) with ICMPv6 time-exceeded and unreachable answers. OSPFv3 (`ipv6 router ospf`, `ipv6 ospf <pid> area`, cost, priority, timers, point-to-point, passive, multi-area (O / OI), stub and totally stubby areas, `default-information originate`, `redistribute connected` / `static` (OE1 / OE2), NSSA and totally NSSA (ON1 / ON2, translation to type 5), `area range` and `summary-prefix` with Null0 discard routes, virtual links (unicast hellos between global addresses through the transit area, `show ipv6 ospf virtual-links`), `distribute-list prefix-list` in / out and `area filter-list` with `ipv6 prefix-list`, `ipv6 mtu` with EXSTART / EXCHANGE on a mismatch unless `ipv6 ospf mtu-ignore`, `%OSPFv3-5-ADJCHG` logs, `show ipv6 ospf [neighbor \| interface \| database \| virtual-links]`). Static routes to Null0. OSPFv3 IPsec authentication is not modelled. RA guard on switches (`ipv6 nd raguard policy` with `device-role host \| router`, `ipv6 nd raguard attach-policy`): advertisements from a rogue router on a host port are dropped and logged (`%SISF-4-PAK_DROP`). Not yet: DHCPv6, IPv6 ACLs, NAT64, MLD and AAAA records |
| **First hop redundancy** | HSRP version 1 and 2 (`standby`), VRRPv2 (`vrrp N ip`), VRRPv3 on IOS XE platforms (`fhrp version vrrp v3`, `vrrp N address-family ipv4 \| ipv6`) and GLBP on routers (`glbp`), on router ports, subinterfaces, SVIs and routed ports. Priority, preempt (with `delay minimum`), timers (msec too), plain and MD5 authentication, names, secondary virtual addresses and learned virtual IPs. Object tracking (`track N interface X line-protocol \| ip routing`) lowers priority (`standby 1 track 1 decrement 20`, `vrrp 1 track`, GLBP `weighting track` with lower / upper thresholds). Hellos and advertisements are real packets in the trace (224.0.0.2 / 224.0.0.102, 224.0.0.18, FF02::66, FF02::12); routers go through Listen, Speak, Standby and Active (VRRP Backup / Master) on lab time with `%HSRP-5-STATECHANGE`, `%VRRP-6-STATE`, `%GLBP-6-STATECHANGE` and `%TRACK-6-STATE` logs. The active router answers ARP (or NS) for the virtual address with the virtual MAC and sends gratuitous ARP when it takes over; GLBP shares hosts across forwarders (round-robin, weighted, host-dependent). For IPv6, HSRP derives the virtual link-local (`standby 1 ipv6 autoconfig`) and only the active router sends RAs, from it, so SLAAC PCs keep their gateway through a failover. Authentication, version and virtual-address mismatches behave as on IOS (`show standby [brief]`, `show vrrp [brief]`, `show glbp [brief]`, `show track [brief]`). Not yet: GLBP for IPv6, BFD, `track ip route` and `standby redirect` |
| **Device access** | Telnet and SSH between devices, through the simulated network (TCP handshake, one data segment per command line, FIN / RST, all in the packet trace; ACLs, NAT and PAT apply). `ssh -l user [-v 2] [-p port] host` and `telnet host [port]` on routers, switches and PCs, or an address at the EXEC prompt; sessions nest up to 8 deep and `exit` returns to the previous device. Servers: routers on any of their addresses, Catalyst 9300/9500 on SVIs and routed ports, the 2960 on its management SVI. `crypto key generate rsa [modulus N]` (needs a hostname and `ip domain-name`; keys are kept with `write memory`, not in the running-config), `crypto key zeroize rsa`, `ip ssh version \| time-out \| authentication-retries`, vty `login` / `login local`, `transport input`, `access-class N in`, `exec-timeout`, `privilege level`, `login block-for` quiet mode, `security passwords min-length`, `clear line vty N`, `show users \| ssh \| ip ssh \| login \| crypto key mypubkey rsa`. The RSA keys and the encryption are represented, not computed: no real SSH runs. Not yet: SSH to IPv6 or virtual (FHRP) addresses |
| **DNS** | The Server appliance's DNS tab is a full DNS server: A, AAAA, CNAME, MX, NS, PTR, SRV and TXT records with TTLs, several addresses per name (round robin) and `*.` wildcards; zones it is authoritative for (an unknown name there is NXDOMAIN), names delegated to another server with NS records, and a forwarder for everything else (another Server or the Internet cloud's 8.8.8.8) with a cache that respects TTLs; and a query log (who asked, the answer, where it came from). Queries travel over IPv4 and IPv6 and show in the packet trace. PCs, the Server itself, routers and switches are clients: `nslookup [-type=TYPE] <name \| address> [server]` (reverse lookups included), `ping` and `tracert` by name (a PC with a global IPv6 address prefers AAAA, `-4` / `-6` choose), `ipconfig /dns` and an IPv6 DNS server in the Edit dialog; on IOS `ip name-server` with IPv4 or IPv6 addresses, `ip host`, `ipv6 host`, `ip domain name \| lookup`, `ping ipv6 <name>` and `show hosts`. Not yet: `ip dns server`, zone transfers, dynamic updates, DNSSEC, DHCPv6 |
| **Web (HTTP / HTTPS)** | The Server appliance's Web tab turns HTTP (TCP 80) and HTTPS (TCP 443) on and holds that server's own pages, with an editor: a default home page (`index.html`), error page (`404.html`) and `style.css` that can be changed and put back, and new `.html`, `.css` or `.txt` pages (50 pages of up to 64 KB, 512 KB together), kept in saved labs; and a log of requests. A PC or the Server opens them by name or address in its **Browser** (links, style sheets, back / forward, and errors that name the step that failed) or with `curl [-I] [-k] [-4 \| -6] <url>`, over IPv4 and IPv6. Every page is DNS, TCP and HTTP packets in the trace, so routing, access lists and NAT port forwarding apply; an HTTP request can be read there, while HTTPS shows only the TLS handshake and "Application Data". HTTPS uses a self-signed certificate (`curl` needs `-k`) and is represented, not computed. Pages are shown in a sandboxed frame: scripts never run, forms are not sent and nothing outside the lab is loaded. Not yet: web servers on the Internet cloud's hosts, `ip http server` on IOS, trusted certificates, virtual hosts |
| **AAA** | `aaa new-model` on routers and Catalyst switches, with method lists for logins (`aaa authentication login default \| NAME` with `group tacacs+ \| radius \| NAME`, `local`, `local-case`, `line`, `enable`, `none`), `aaa authentication enable default`, exec authorization (`aaa authorization exec`, `aaa authorization console`) and accounting (`aaa accounting exec \| commands 15 ... start-stop`); the next method is tried only when no answer comes, never after a rejection, and without exec authorization a login lands at level 1. Servers: `tacacs server` / `radius server` (address, key, ports, timeout), `tacacs-server host` / `radius-server host`, `aaa group server`, `ip tacacs \| radius source-interface`; line `login authentication`, `authorization exec`, `accounting exec`; `login on-success \| on-failure log`. The Server appliance's Services panel has an AAA tab: TACACS+ (TCP 49) and RADIUS (UDP 1812 / 1813) on or off, clients with shared keys, users with privilege levels, and a log of what it answered. Requests are packets in the trace (ACLs, NAT and routing apply); passwords and keys never travel in them, and the encryption is represented, not computed. `show aaa servers \| sessions \| method-lists all`, `show tacacs`, `test aaa group`. Saved labs keep the Server's shared keys, and the password hashes of its AAA users and FTP accounts, encrypted with a key derived from `SECRET_KEY`; `python manage.py encrypt_saved_keys [--dry-run]` does the same for labs and assignments saved by earlier versions. Not yet: per-command authorization, 802.1X, server dead-time, IPv6 servers |
| **Clock and NTP** | Device clocks start unset at 1 March 1993 and run on lab time (`show clock [detail]`, `clock set`, `clock timezone`); log lines carry the device time (`*Mar  1 00:02:13.412:`). `ntp master [stratum]`, `ntp server <ip> [prefer]`, `ntp source <iface>`: NTP requests and replies are UDP 123 packets in the trace, clients poll every 64 s of lab time and synchronise after two good replies (`%NTP-5-PEERSYNC`), and lose sync when the reach register empties (`%NTP-4-PEERUNREACH`); `show ntp status`, `show ntp associations [detail]`. Not yet: authentication, peers, broadcast mode, summer time |
| **File transfer** | `copy running-config \| startup-config \| flash:FILE tftp: \| ftp: \| scp:` and back (`copy tftp: running-config \| startup-config \| flash:`), with the IOS prompts (`Address or name of remote host []?`, `Destination filename [r1-confg]?`, overwrite confirm) or URLs (`tftp://host/file`, `ftp://user:password@host/file`, `scp://user@host/file`). TFTP (UDP 69) runs with transfer IDs as in RFC 1350: the server answers from a new port, 512-byte blocks are acknowledged one by one, one retransmission, then `Timed out`; errors map to IOS messages (No such file, Permission denied, No space left, Socket error). FTP uses a control connection to port 21 and a passive data connection (227 reply, ports 50000-50999 reserved per client); NAT translates the 227 address for a server behind static NAT. SCP goes to another router or switch with `ip scp server enable` over its SSH server, so vty, `transport input`, `access-class`, `login block-for` and AAA apply, and it needs exec authorization at level 15. `ip ftp username \| password \| source-interface`, `ip tftp source-interface`, `delete flash:`, `dir` / `show flash:` with free space. A copy changes nothing until the whole file arrived: into the running-config it merges line by line (errors printed), into the startup-config it replaces it and is read at the next boot. The Server appliance's Services panel has a Files tab: TFTP and FTP on or off, FTP accounts (anonymous read-only too), the files received (view, delete), the platform IOS images (read only) and a transfer log. Every packet is in the trace; FTP passwords travel only as a digest (`PASS ****`), and file contents are not in the trace. Simplified: an IOS image is a name and a size, sent as at most 16 summarised blocks, and cannot be booted. Not yet: active FTP, SFTP, HTTP copy, `boot system`, a TFTP or FTP server on IOS |
| **SNMP** | An agent on routers and switches: `snmp-server community WORD [view V] RO \| RW [ACL]`, `location`, `contact`, `view V OID included \| excluded`, `group G v3 noauth \| auth \| priv [read V] [write V] [notify V] [access ACL]`, `user U G v3 [auth md5 \| sha PASSWORD [priv des \| 3des \| aes 128 \| 192 \| 256 PASSWORD]] [access ACL]`, `host A [traps \| informs] [version 1 \| 2c \| 3 noauth \| auth \| priv] NAME`, `enable traps [snmp authentication linkdown linkup coldstart warmstart] [config]`, `trap-source`, and `show snmp [community \| host \| user \| group \| view \| engineID]` with the packet and USM counters. Get, GetNext and Set on UDP 161 with SNMPv1, v2c and v3: the system group (sysDescr, sysObjectID, sysUpTime, sysContact, sysName, sysLocation; Set changes sysName, sysContact, sysLocation in the running-config, all or nothing) and the interface table (ifIndex, ifDescr, ifType, admin and oper status, packet and error counters). Errors as each version has them (noSuchName, badValue in v1; noSuchObject, noSuchInstance, endOfMibView, noAccess, notWritable, wrongType, wrongValue in v2c and v3). SNMPv3 USM: an unknown user, a level the user has no key for, a wrong digest or privacy password get the RFC 3414 report; a level below the group's, or a group access list, gets authorizationError; views decide what each community or group reads and writes. Traps and informs go to UDP 162 as lab time passes: coldStart at boot and reload, linkDown / linkUp, authenticationFailure and the config-change trap; informs are acknowledged and retried once. The Server appliance's SNMP tab is the manager: poll an agent (get the system group, walk the interface table or any subtree, set an object) with a community or v3 user, and a trap receiver with v3 users and a log. v1 / v2c communities travel in clear text in the trace; at authPriv the trace shows only the user, level and "encrypted PDU", and v3 passwords are stored only as key hashes, encrypted in saved labs with a key from the server's `SECRET_KEY` (if it changes, the users have to be created again; users are not in the running-config, as on IOS). Simplified: no BER encoding, only the objects above, no GetBulk, no engine-ID discovery or time window, IPv4 only |
| **EtherChannel** | LACP and PAgP mode negotiation |
| **Access lists** | Numbered and named standard and extended IPv4 ACLs (`access-list`, `ip access-list standard \| extended`, sequence numbers, `remark`, `resequence`), `ip access-group in \| out` on router ports, subinterfaces, SVIs and routed ports. Entries match protocol, addresses with wildcards, TCP / UDP ports (`eq`, `neq`, `lt`, `gt`, `range`), ICMP types and `established`; first match wins with an implicit deny; an inbound list also filters OSPF hellos and DHCP. Denied packets get ICMP administratively prohibited (`U` in ping, `!A` in traceroute); per-entry match counters, `log` / `log-input` (%SEC-6-IPACCESSLOG), `show access-lists`, `clear access-list counters` |
| **NAT and PAT** | `ip nat inside` / `ip nat outside`; static one-to-one and port mappings (`ip nat inside source static [tcp \| udp]`); dynamic pools (`ip nat pool`, `ip nat inside source list <acl> pool <name>`); PAT on a pool or the outside interface (`overload`). The access list picks the inside hosts; unmatched traffic goes untranslated and a full pool drops it. PAT keeps flows apart by rewriting the ICMP echo ID and UDP ports, and ICMP errors are translated back so traceroute works through NAT. The router answers ARP for its static and pool addresses. Translations time out as on IOS; `show ip nat translations [verbose]`, `show ip nat statistics`, `clear ip nat translation *` |
| **Internet cloud** | A simulated ISP to cable routers to (nothing leaves the lab). Each of its three ports is a customer link with the ISP's address on it (203.0.113.1/24, 198.51.100.1/24 and 192.0.2.1/24 at first). Well-known hosts answer ping and traceroute (8.8.8.8, 1.1.1.1, 9.9.9.9, www.example.com, www.cisco.com, ...), the public resolvers answer DNS for their names, and traceroute shows the ISP edge, the ISP core (100.64.0.1) and the host. Packets from private addresses are dropped with a packet-trace reason, so a lab needs NAT to reach it; sites on different ports reach each other's public addresses. The ISP hands out addresses by DHCP on every port (static ones work too). It has no console: its panel sets the ISP address of each port (/8 to /31) and the Internet hosts (address, name, whether it answers DNS) while the lab runs, and the lab keeps them. Private, duplicate and overlapping addresses are refused |
| **IP telephony** | A call server on the ISR routers like Cisco CME (`telephony-service`, `ephone-dn`, `ephone`, `auto assign`, DHCP `option 150`; the ASR 1001-X has no CME but takes SIP trunks). Phones fetch their configuration over TFTP, register over Skinny and keep alive; calls ring, connect and send RTP voice phone to phone, all as packets in the trace (`show ephone`, `show ephone-dn summary`, `show telephony-service`). SIP trunks join two call servers: `dial-peer voice ... voip` with `destination-pattern`, `session protocol sipv2` and `session target`, plus `voice service voip`; INVITE, ringing, answer, BYE/CANCEL and the failure responses (404, 480, 486, 603) are SIP packets between the routers (`show dial-peer voice summary`, `show sip-ua calls`). A dedicated CUCM appliance is a call server of its own, set up in a CUCM Administration panel: auto-registration with a number range, phones by MAC, directory numbers with display names, SIP trunks with route patterns (`2XXX`, `9!`) to CME routers or another CUCM, plus live registrations, active calls and phone reset |
| **CLI** | User / privileged / config modes, `show` commands with IOS-style output, `do`, `|` filters, `interface range`. PCs also take `ipconfig` |
| **Engine** | Deterministic discrete-event simulation with replayable traces, implemented in pure Python with no runtime dependencies |

### Platform

- JWT authentication with persistent users and **Admin / Instructor / Student** roles, enforced by the API
- Admin user management, with email invitations (the user sets their own password from a one-time link) and a resend button
- Forgot password: a one-time reset link by email, valid for an hour
- Administrators' **Platform settings** page (`/admin/settings`): turn **self-registration** on or off. Off, the API refuses sign-up, the sign-up page says to ask an administrator for an invitation and the sign-up links are hidden; administrators still add people (Add user, CSV import, invitations). On by default
- CSV import of up to 500 people at a time (`email`, `first_name`, `last_name`, `role`): a preview of every line first, then the accounts are created as invited, emailed their invitations and, optionally, enrolled in a course
- Administrators' **Email** page (`/admin/email`): delivery set-up, a test email and the log of recent emails. The SMTP server can be saved there (host, port, STARTTLS / SSL, username, password, from address); it is stored in the database with the password encrypted (Fernet, keyed from `SECRET_KEY`), used straight away instead of the `EMAIL_*` values in `.env`, and turning it off or forgetting it falls back to `.env`
- **Email users**: administrators write a plain-text message to chosen people (from the Users page), everyone, everyone with a role, or a course's students; only active accounts get it, the recipients are counted first, and replies go to the sender
- Administrators can change another person's **sign-in email or password** (typed or generated; it signs them out everywhere), or email them a password reset link; the person is told by email, never with the password
- **Automatic checks** on lab assignments, run on each student's saved lab after a minute of lab time: ping, PC address, DHCP lease, interface (status, access / trunk / routed, access VLAN, address), VLAN (name, access ports), route (connected / static / OSPF intra-area, inter-area, external or NSSA external, next hop), OSPF adjacency (FULL, 2WAY or stuck in EXSTART / EXCHANGE, on a port), OSPF interface (area, cost, DR / BDR / DROTHER role, passive, network type), OSPF router (router ID, ABR, ASBR), access list (the list applied to a port, in or out, permits or denies a ping, IP, or a TCP / UDP port between two addresses, so any equivalent list passes), NAT (a router translates an inside host on its way to an outside address, optionally to a given address or any address of a pool, or leaves it untranslated), remote login (from a device, SSH or Telnet to an address with a username and password, landing at user or privileged EXEC and optionally authenticated by the local database, TACACS+ or RADIUS, or refused), NTP (a clock synchronised, optionally to a given server; the check waits up to five minutes of lab time on a copy of the lab), backup file (a Server holds a file such as a copied configuration, optionally containing some lines), SNMP (from a Server, a Get to an address is answered, optionally with a sysName / sysLocation / sysContact value, or refused, by community or SNMPv3 user and level; or the Server received a given trap from it), CDP neighbour, spanning-tree root, running-config lines (anywhere or under a section such as `interface Gi0/1`) and show output (several lines, or regular expressions). Each check has points, an optional label, a hint shown when it fails and a group; an all-or-nothing group only scores when every check in it passes. Instructors can have checks suggested from a finished solution lab (passwords and SNMP communities become patterns, so any value passes) and pick which to add
- **The assignment beside the lab**: in the workspace, an assignment lab has an Assignment tab next to the lab inspector, with the instructions, due date, turn-ins left and the automatic checks (and Check my work when the instructor allows it)
- **Markdown** in assignment instructions and in grading feedback (headings, lists, task lists, tables, links and configuration blocks), written in an editor with Write / Preview tabs and a formatting toolbar. Raw HTML is never rendered
- **Grading**: a class progress panel on each assignment, a queue that opens the oldest work waiting for a grade and goes on to the next one (Return & next, Skip), quick grades (the checks' suggestion, full marks, 0) and a gradebook with colour-coded grades, filters for work to grade and missing work, and pinned headers and totals. Missing work can be graded too, one student at a time or a 0 for everyone who turned nothing in
- **Late work and resubmissions**: each assignment either accepts late work (marked late) or closes at the due date, and lets students turn it in again as often as they like, up to a limit, or not at all. An extension reopens a closed assignment for one student, and the instructor can allow a student one more turn-in when grading
- **Question bank** (`/questions`, instructors and administrators): single answer, multiple select, true/false, drag and drop (matching and sorting into groups), putting in order, fill in the blank (text, numbers with a tolerance, IP addresses and masks), subnetting problems that give every student other numbers, AI answers to judge, and labs. Each can have a console exhibit and a network diagram, an explanation, a topic, a difficulty and a certification domain (CCNA v2.0, ENCOR, SPCOR). Every edit of a published question is a new version, so exams already set keep the wording they had. The bank has a tab with a count for each status, filters that stay in the address, and bulk actions (publish, move to drafts, share, archive, delete). Questions can be shared with other instructors and imported from CSV, with a preview of every row (subnetting problems, labs and AI answers are written in the form); a sample file has 45 original CCNA starter questions. Instructors and administrators download questions as a **PDF or Excel file**, with the answers and explanations or as a paper without them: the whole bank, what the filters show, the selected ones, or the questions of one exam (up to 500 from the bank at a time; a lab is only named in the file, and the PDF's fonts cover Western European characters)
- **Lab questions**: the student configures or troubleshoots a lab inside the exam. The question has its own copy of a starting lab and the same automatic checks as assignments (also suggested from a solution lab). The lab opens in the workspace with the task and the time left beside it and saves itself as the student works, running configurations included, so a forgotten `write memory` costs nothing. The checks run when the student submits (or checks the answer), and the question earns the share of its points they passed
- **Network diagrams**: a question can show a diagram drawn from one of the author's labs, with names, notes and port names the author can change or hide. Only the drawing is kept with the question, never a configuration. The same devices and cables are listed as text below it
- **Packet captures**: an instructor runs a lab, narrows its packet capture with a filter or to one link, and saves what is left (up to 200 packets) for questions. Any type of question can show it; the student filters the packets and opens their headers as in the lab's own capture view, without a lab running. Students never see a capture's name, and no password or key is ever in one
- **AI answers**: what someone asked an AI assistant and what it answered, in parts; the student says which parts are correct, risky or wrong (CCNA v2.0 domain 5). The text is written by the author, no AI model is used
- **Question review**: an author can ask another instructor to review a draft. The reviewer approves it, which publishes it, or sends it back with a comment; both see every step, and a question changed since the reviewer read it can't be approved unseen. Publishing without a review still works
- **Exams** in a course: a timed exam, a Cisco-style exam, a practice test or a study quiz with feedback after each question. The Cisco-style exam shows one question at a time without going back, draws questions by the certification's domain weights (CCNA v2.0, ENCOR v1.2 and SPCOR v1.1) and reports a score per domain; each of these can also be set on its own. Opening and closing times, time limit, attempts, pass mark, shuffled questions and options, a random draw per student that keeps the mix of topics, partial credit, and when students see the answers (after each question, when they submit, once the exam has closed for everyone, or never). The server keeps the time; answers are saved as they are chosen and sent again if the connection drops. Before handing in, the student looks over a list of every question, with the unfinished and flagged ones a click away (not in a one-way exam). Number keys choose an option, N and P turn the page and F flags, unless switched off; the clock can be hidden until the last five minutes
- **Exam lock** (optional, per exam, also inside its labs): copying the questions and pasting text from elsewhere are blocked, and leaving for another tab, window or page is noticed. Each one is a warning the student has to confirm, and at the number you choose (1 to 20, or never) the server submits the exam with the answers saved by then. Students are told the rules before they start, and copying and pasting their own text still works. Results show how many warnings each attempt had, and the attempt shows when and what for. A browser can't stop someone from using a phone or a second computer, so a warning is a reason to ask, not proof
- **Exam results**: score spread, topics, what students chose on each question, every attempt and a CSV export. A bad question can stop counting, which scores everyone again; a student can be given extra time, attempts or a later closing. An instructor can change the points of a question in one student's attempt, always with a reason, and go back to the automatic points; the student is told, and every change stays in the attempt's history. Graded exams are columns in the gradebook
- Labs dashboard and sample labs
- **Landing page** (`/`): an OSPF network whose cables visitors can cut, one ping followed header by header, console sessions and a question to try. Paths, headers and console output are recorded from the simulator; `python apps/web/scripts/record_landing.py` records them again. Motion stops with the Pause button or the system's reduced-motion setting

---

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        WEB["<b>apps/web</b><br/>Next.js 15 · React 19<br/>React Flow canvas · xterm.js consoles"]
    end
    subgraph Server
        API["<b>services/api</b><br/>Django 5.1 · DRF · SimpleJWT<br/>accounts · labs · courses · exams"]
        SIM["<b>packages/simulator-core</b><br/>pure-Python network simulator"]
        DB[("SQLite (dev)<br/>PostgreSQL (prod)")]
    end
    WEB -- "REST /api/v1 (JWT)" --> API
    API -- "in-process sessions" --> SIM
    API --> DB
```

The simulator is a standalone package: it can be imported, tested and run
without Django, a database or the web app. The API holds one simulation
session per running lab and turns console commands, link changes and pings
into calls on it.

---

## Repository layout

```text
NetlabAcademy/
├── apps/
│   └── web/                    Next.js frontend (canvas, consoles, dashboard, admin)
├── services/
│   └── api/                    Django + DRF backend
│       └── apps/
│           ├── accounts/       users, roles, JWT auth
│           ├── labs/           saved labs + simulation sessions
│           ├── courses/        course content
│           └── exams/          question bank, exams and attempts
├── packages/
│   └── simulator-core/         standalone network simulator (stdlib only)
│       ├── simulator_core/
│       │   ├── simulation.py   event engine, link and interface state
│       │   ├── devices/        host, router, switch (forwarding)
│       │   ├── cli/            IOS CLI: engine, session, one module per topic
│       │   ├── l2/             STP, CDP, DTP, err-disable, port security, ...
│       │   └── l3/             routing
│       └── tests/
├── docs/                       design notes and reports
├── .github/
│   ├── workflows/              GitHub Actions (lines-of-code)
│   └── scripts/loc.py          line counter used by the workflow
├── run_project.py              one-command development launcher
└── PROJECT_SPEC.md             product specification
```

---

## Getting started

### Prerequisites

| Tool | Version |
| :-- | :-- |
| Python | 3.12 or newer |
| Node.js | 20 or newer |
| git | any recent version |
| PostgreSQL | 15 or newer (production only; development uses SQLite) |

### One command

```sh
python run_project.py
```

The launcher creates the Python virtual environment, installs the backend,
simulator and frontend dependencies, runs the migrations, builds the
frontend and starts both servers:

| Service | URL |
| :-- | :-- |
| Web app | http://localhost:3000 |
| API | http://localhost:8000/api/v1/ |
| Django admin | http://localhost:8000/admin/ |
| Health check | http://localhost:8000/health/ |

Running labs live in lab worker processes, one CPU core each, on ports
8101 and up (only the web server talks to them). By default there is one per
CPU core beyond the first, at most 4; `--lab-workers N` changes that, and
`--lab-workers 0` runs labs in the API process.

Administrators' **Live labs** page (`/admin/simulations`) shows the server's
CPU and memory, each API process, and charts of labs, people, CPU and memory
over the last hour to the last 90 days. The API saves a sample every minute
in the database (`USAGE_SAMPLE_SECONDS`, `0` turns it off) and keeps
`USAGE_KEEP_DAYS` days (90).

Invitations and password resets are sent by email. Until a mail server is
set in `services/api/.env`, they are printed in the API's console instead.
To send them for real, set `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`,
`EMAIL_HOST`, `EMAIL_PORT` (STARTTLS, usually 587), `EMAIL_HOST_USER`,
`EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL`, and `FRONTEND_URL` to the
address people open the site at (the links in the emails use it).

Options: `--skip-pull`, `--skip-frontend-build`, `--skip-migrate`,
`--lab-workers N`.
Press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop all servers.

<details>
<summary><b>Manual setup</b></summary>

#### Backend API

```sh
cd services/api
python -m venv ../venv
# Windows: ..\venv\Scripts\activate   macOS/Linux: source ../venv/bin/activate
pip install -r requirements.txt
pip install -e ../../packages/simulator-core
cp .env.example .env          # set SECRET_KEY etc.
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

#### Frontend

```sh
cd apps/web
npm install
cp .env.local.example .env.local
npm run dev
```

</details>

---

## Testing

| Suite | Command |
| :-- | :-- |
| Simulator | `cd packages/simulator-core && python -m pytest` |
| API | `cd services/api && python -m pytest` |
| Frontend type check | `cd apps/web && npx tsc --noEmit` |
| Frontend lint | `cd apps/web && npm run lint` |

---

## Lines of code

Updated automatically by the
[Lines of code workflow](.github/workflows/lines-of-code.yml) on every push
to `main`. Run `python .github/scripts/loc.py` to see the same table
locally.

<!-- LOC:START -->
| Language | Files | Code | Comments | Blank | Share of code |
| :-- | --: | --: | --: | --: | :-- |
| Python | 386 | 84,338 | 14,484 | 15,356 | `██████████████░░░░░░` 71.5% |
| TSX | 144 | 26,781 | 1,474 | 2,112 | `█████░░░░░░░░░░░░░░░` 22.7% |
| TypeScript | 32 | 4,465 | 895 | 645 | `█░░░░░░░░░░░░░░░░░░░` 3.8% |
| Markdown | 5 | 1,083 | 0 | 311 | `░░░░░░░░░░░░░░░░░░░░` 0.9% |
| JSON | 3 | 749 | 0 | 0 | `░░░░░░░░░░░░░░░░░░░░` 0.6% |
| CSS | 2 | 411 | 60 | 68 | `░░░░░░░░░░░░░░░░░░░░` 0.3% |
| HTML | 7 | 64 | 0 | 0 | `░░░░░░░░░░░░░░░░░░░░` 0.1% |
| YAML | 1 | 36 | 3 | 8 | `░░░░░░░░░░░░░░░░░░░░` 0.0% |
| TOML | 1 | 26 | 0 | 6 | `░░░░░░░░░░░░░░░░░░░░` 0.0% |
| JavaScript | 2 | 16 | 0 | 5 | `░░░░░░░░░░░░░░░░░░░░` 0.0% |
| INI | 1 | 4 | 0 | 0 | `░░░░░░░░░░░░░░░░░░░░` 0.0% |
| **Total** | **584** | **117,973** | **16,916** | **18,511** | |
<sub>Counted by <code>.github/scripts/loc.py</code> on every push to <code>main</code> (git-tracked files; lockfiles, migrations and this README excluded). Last updated 2026-12-19.</sub>
<!-- LOC:END -->

---

## Project status

| Area | Status |
| :-- | :-- |
| Network simulator (L2, VLANs, STP, DTP, L3, OSPF, IPv6, CDP, CLI) | Working, under active development |
| Lab workspace (canvas, consoles, live links, lab log) | Working |
| Saved labs | Working |
| Users, roles and admin user management | Working |
| Full role-based access control | In progress |
| Courses, assignments, automatic checks and grading | Working |
| Question bank and exams (multiple choice, multiple select, true/false, drag and drop, ordering, fill-in, subnetting, AI answers, labs, network diagrams), question review, PDF and Excel downloads, an exam lock with automatic submission, manual point changes with history. Assignments and exams share by link, which opens only for active accounts enrolled in the course | Working |
| Packet capture view (filters, decoded layers, capture on a link, text export) | Working |
| Packet capture questions | Working |
| CCNA 200-301 v2.0 coverage (IPv4 ACLs, NAT/PAT, an Internet cloud, IPv6 with OSPFv3 and RA guard, HSRP/VRRP/GLBP, SSH/Telnet, NTP, AAA, TFTP/FTP/SCP and SNMP done; wireless to come) | In progress |
| CCNP Enterprise (ENCOR) coverage (EIGRP, BGP, VRF, QoS, NETCONF) | Planned |
| CCNP Service Provider (SPCOR) coverage (IS-IS, MPLS, L3VPN, Segment Routing) | Planned |

The targets and the topic-by-topic coverage table are in [PROJECT_SPEC.md](PROJECT_SPEC.md) (sections 1.3 and 6.9).

---

## Design principles

- **Modular monolith.** One Django project with domain apps (`accounts`, `labs`, `courses`, `exams`). No microservices without a measured need.
- **Independent simulator.** `packages/simulator-core` depends only on the Python standard library. It can be imported and tested without Django, a database or the frontend.
- **IOS fidelity first.** Command syntax, `show` output, error messages and protocol behaviour follow real Cisco IOS, and are checked by tests.
- **Deterministic.** A simulation with the same seed and the same commands produces the same trace, so labs can be replayed and graded.
- **Server-side security.** Roles are enforced on every API request; the frontend only reflects them.
