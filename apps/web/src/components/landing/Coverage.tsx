/** What can be practised today, and what can't yet. Keep in step with the README's status table. */

const WORKS = [
  "VLANs, trunks, DTP and VTP", "PVST+ and Rapid PVST+", "EtherChannel with LACP and PAgP", "Inter-VLAN routing",
  "Static routes and OSPFv2", "IPv4 access lists", "NAT and PAT", "DHCP servers, clients and relay",
  "Port security and DHCP snooping", "CDP, LLDP, SPAN and syslog", "IP phones, CME and SIP trunks", "Password recovery",
];
const NOT_YET = ["IPv6", "HSRP and VRRP", "AAA", "Wireless", "EIGRP and BGP", "IS-IS, MPLS and Segment Routing"];

export function Coverage() {
  return (
    <section className="bg-ink text-white">
      <div className="mx-auto grid max-w-[1440px] gap-x-16 gap-y-12 px-5 py-20 sm:px-8 lg:grid-cols-[minmax(0,8fr)_minmax(0,4fr)] lg:py-28">
        <div>
          <h2 className="land-display text-[clamp(1.8rem,4vw,3.4rem)] leading-none text-cable">What you can practise now</h2>
          <ul className="mt-8 grid gap-x-10 sm:grid-cols-2">
            {WORKS.map((w) => <li key={w} className="border-t border-edge py-3 text-lg font-medium">{w}</li>)}
          </ul>
        </div>
        <div>
          <h2 className="land-display text-[clamp(1.8rem,4vw,3.4rem)] leading-none text-screen-muted">Not yet</h2>
          <ul className="mt-8">
            {NOT_YET.map((w) => <li key={w} className="border-t border-edge py-3 text-lg text-screen-muted">{w}</li>)}
          </ul>
          <p className="mt-4 text-sm leading-relaxed text-screen-muted">
            We&apos;re working through CCNA 200-301 v2.0 first. CCNP Enterprise and Service Provider come after it.
          </p>
        </div>
      </div>
    </section>
  );
}
