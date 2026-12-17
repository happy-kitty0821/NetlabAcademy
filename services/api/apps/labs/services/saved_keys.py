"""
apps.labs.services.saved_keys
-----------------------------
SNMPv3 keys in what a lab keeps between runs.

The simulator keeps a v3 user's authentication and privacy keys as hashes
of the passwords.  A saved lab travels through the API and can be opened by
other people (shared labs, assignments), so the hashes never leave the
server: ``seal`` replaces them with one encrypted ``key`` and ``unseal``
puts them back when the lab boots.

AES-SIV with a key derived from ``SECRET_KEY``, bound to the user's name.
It is deterministic on purpose: an unchanged user gives the same text, so a
lab nobody touched doesn't look changed.  If ``SECRET_KEY`` changes the
keys can't be read any more; those users are left out, with a message, and
have to be created again.

Labs saved before this hold the bare hashes: they still load, and are
sealed the next time the lab is stopped or saved.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
from django.conf import settings

_HASHES = ("auth_hash", "priv_hash")


def _cipher() -> AESSIV:
    return AESSIV(hashlib.sha256(b"netlab-saved-snmp-keys:" + settings.SECRET_KEY.encode()).digest())


def _seal_user(user: dict[str, Any]) -> dict[str, Any]:
    sealed = {k: v for k, v in user.items() if k not in _HASHES}
    hashes = {k: user[k] for k in _HASHES if user.get(k)}
    if hashes:
        token = _cipher().encrypt(json.dumps(hashes, sort_keys=True).encode(),
                                  [str(user.get("name") or "").encode()])
        sealed["key"] = base64.urlsafe_b64encode(token).decode()
    return sealed


def _unseal_user(user: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The user with its key hashes, or None when the key can't be read."""
    if "key" not in user:
        return user
    try:
        hashes = json.loads(_cipher().decrypt(base64.urlsafe_b64decode(str(user["key"]).encode()),
                                              [str(user.get("name") or "").encode()]))
    except (InvalidTag, ValueError):
        return None
    return {**{k: v for k, v in user.items() if k != "key"}, **{k: hashes.get(k, "") for k in _HASHES}}


def _map_users(config: dict[str, Any], change) -> dict[str, Any]:
    """*config* with every list of SNMPv3 users (a router's, the Server's) put through *change*."""
    config = dict(config)
    if isinstance(config.get("snmp_users"), list):
        config["snmp_users"] = change(config["snmp_users"])
    services = config.get("services")
    snmp = services.get("snmp") if isinstance(services, dict) else None
    if isinstance(snmp, dict) and isinstance(snmp.get("users"), list):
        config["services"] = {**services, "snmp": {**snmp, "users": change(snmp["users"])}}
    return config


def seal(config: dict[str, Any]) -> dict[str, Any]:
    """What a device keeps (simulator_core.startup.lab_state), safe to send and store."""
    return _map_users(config, lambda users: [_seal_user(u) for u in users])


def unseal(config: Any) -> tuple[Any, list[str]]:
    """(the config for the simulator, a message for every user whose key can't be read)."""
    if not isinstance(config, dict):
        return config, []
    errors: list[str] = []

    def change(users: list) -> list:
        kept = []
        for user in users:
            opened = _unseal_user(user) if isinstance(user, dict) else user
            if opened is None:
                errors.append(f"snmp user {str(user.get('name') or '?')[:32]}: its saved key can't be "
                              "read, create the user again")
            else:
                kept.append(opened)
        return kept

    return _map_users(config, change), errors


__all__ = ["seal", "unseal"]
