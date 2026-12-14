"""
Telnet and SSH servers on routers and switches: which vty line takes a
connection (l3/tcp.py asks on every SYN), and the IOS rules that refuse one.

A connection is admitted when:

- it is for port 22 (SSH) or 23 (Telnet) on a router or IOS switch (a
  generic device has no console, so no vty either);
- login block-for is not in its quiet period;
- for SSH, the device has an RSA key pair (``crypto key generate rsa``) and,
  with ``ip ssh version 2``, one of at least 768 bits;
- a vty line is free whose ``transport input`` allows the protocol (IOS
  takes the first such line);
- that line's ``access-class ... in`` permits the client's address.

The login itself (passwords, privilege) runs in the CLI (cli/remote.py).
"""

from __future__ import annotations

from typing import Optional

from simulator_core.frames import IPv4Packet

SSH_V2_MIN_MODULUS = 768


def ssh_enabled(config) -> bool:
    """SSH runs once a key pair exists (and is big enough for version 2)."""
    if not config.rsa_modulus:
        return False
    return config.ssh_version != 2 or config.rsa_modulus >= SSH_V2_MIN_MODULUS


def ssh_version_text(config) -> str:
    """'2.0' with "ip ssh version 2", '1.5' with version 1, else '1.99' (both)."""
    return {2: "2.0", 1: "1.5"}.get(config.ssh_version, "1.99")


def transport_allows(line, app: str) -> bool:
    allowed = [t.lower() for t in line.transport_input]
    if "none" in allowed:
        return False
    return "all" in allowed or app in allowed


def access_class_permits(owner, line, pkt: IPv4Packet) -> bool:
    """The line's ``access-class <acl> in`` on the client's address (no list: permit)."""
    name = line.access_class_in
    if not name:
        return True
    from simulator_core.l3 import acl
    st = acl.peek_state(owner)
    lst = st.lists.get(name) if st is not None else None
    if lst is None:
        return True
    permitted, ace = lst.evaluate(acl.flow_of(pkt))
    if ace is not None:
        ace.matches += 1
    return permitted


def admit(sim, owner, pkt: IPv4Packet) -> Optional[int]:
    """The vty line a connection for *pkt* (a SYN) gets, or None to refuse it."""
    from simulator_core import generic
    from simulator_core.l3 import tcp
    from simulator_core.types import DeviceModel
    device = getattr(owner, "_device", None)
    if (device is None or device.model not in (DeviceModel.ROUTER, DeviceModel.SWITCH)
            or generic.is_generic(device)):
        return None
    seg = pkt.tcp
    app = {tcp.SSH_PORT: "ssh", tcp.TELNET_PORT: "telnet"}.get(seg.dst_port)
    if app is None or seg.app != app:
        return None
    config = device.config
    st = tcp.state(owner)
    if st.quiet_until > sim.lab_time:
        return None
    if app == "ssh" and not ssh_enabled(config):
        return None
    busy = {c.vty for c in st.servers()}
    for line in config.vty_lines:
        if line.line_num in busy or not transport_allows(line, app):
            continue
        return line.line_num if access_class_permits(owner, line, pkt) else None
    return None


def login_failed(sim, owner, config, user: str, source, port: int, when: str) -> Optional[str]:
    """
    Count a failed vty login for ``login block-for``; returns the
    %SEC_LOGIN-1-QUIET_MODE_ON text when the device goes quiet.
    """
    if config.login_block is None:
        return None
    from simulator_core.l3 import tcp
    block_for, attempts, within = config.login_block
    st = tcp.state(owner)
    now = sim.lab_time
    st.failures = [t for t in st.failures if now - t < within] + [now]
    if len(st.failures) >= attempts and st.quiet_until <= now:
        st.quiet_until = now + block_for
        st.failures.clear()
        return (f"Still timeleft for watching failures is {block_for} secs, [user: {user}] "
                f"[Source: {source}] [localport: {port}] [Reason: Login Authentication Failed] "
                f"[ACL: sl_def_acl] at {when}")
    return None
