"""
apps.labs.services.saved_keys
-----------------------------
Keys and password hashes in what a lab keeps between runs: SNMPv3 users (a
router's, a switch's, the Server's) and the Server's AAA shared keys, AAA
users and FTP accounts.

A saved lab travels through the API and can be opened by other people
(shared labs, assignments), so these never leave the server readable:
``seal`` replaces them with one encrypted text per entry and ``unseal``
puts them back when the lab boots.

AES-SIV with a key derived from ``SECRET_KEY``, bound to the entry it came
from (its kind and name).  It is deterministic on purpose: an unchanged
entry gives the same text, so a lab nobody touched doesn't look changed.
If ``SECRET_KEY`` changes the keys can't be read any more; those entries
are left out, with a message, and have to be entered again.

Labs saved before this hold the bare values: they still load, and are
sealed the next time the lab is stopped or saved, or all at once with
``manage.py encrypt_saved_keys``.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, NamedTuple, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
from django.conf import settings


class _Kind(NamedTuple):
    """One list of entries with something secret in them."""

    path: tuple[str, ...]      # where the list is in a device's config
    label: str                 # what an entry is called in messages
    name: str                  # the field that names an entry
    secrets: tuple[str, ...]   # the fields to encrypt ...
    sealed: str                # ... and the field that holds them encrypted
    again: str                 # what to do when they can't be read

    def bound_to(self, entry: dict[str, Any]) -> list[bytes]:
        name = str(entry.get(self.name) or "").encode()
        # (SNMPv3 keys are bound to the name alone: labs are saved that way.)
        return [name] if self.label == "snmp user" else [self.label.encode(), name]


_SNMP = ("snmp user", "name", ("auth_hash", "priv_hash"), "key", "create the user again")
_KINDS = (
    _Kind(("snmp_users",), *_SNMP),
    _Kind(("services", "snmp", "users"), *_SNMP),
    _Kind(("services", "aaa", "clients"), "aaa client", "address", ("key",), "sealed", "enter the key again"),
    _Kind(("services", "aaa", "users"), "aaa user", "username", ("password_hash",), "sealed",
          "create the user again"),
    _Kind(("services", "files", "accounts"), "ftp account", "username", ("password_hash",), "sealed",
          "create the account again"),
)


def _cipher() -> AESSIV:
    return AESSIV(hashlib.sha256(b"netlab-saved-snmp-keys:" + settings.SECRET_KEY.encode()).digest())


def _seal_entry(kind: _Kind, entry: Any) -> Any:
    secrets = {k: entry[k] for k in kind.secrets if entry.get(k)} if isinstance(entry, dict) else {}
    if not secrets:
        return entry if not isinstance(entry, dict) else {
            k: v for k, v in entry.items() if k not in kind.secrets}
    token = _cipher().encrypt(json.dumps(secrets, sort_keys=True).encode(), kind.bound_to(entry))
    return {**{k: v for k, v in entry.items() if k not in kind.secrets},
            kind.sealed: base64.urlsafe_b64encode(token).decode()}


def _unseal_entry(kind: _Kind, entry: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The entry with its secrets, or None when they can't be read."""
    if kind.sealed not in entry:
        return entry
    try:
        secrets = json.loads(_cipher().decrypt(
            base64.urlsafe_b64decode(str(entry[kind.sealed]).encode()), kind.bound_to(entry)))
    except (InvalidTag, ValueError):
        return None
    return {**{k: v for k, v in entry.items() if k != kind.sealed},
            **{k: secrets.get(k, "") for k in kind.secrets}}


def _map_list(config: dict[str, Any], path: tuple[str, ...], change) -> dict[str, Any]:
    """*config* with the list at *path*, if there is one, put through *change*."""
    inner = config.get(path[0])
    if len(path) == 1:
        return {**config, path[0]: change(inner)} if isinstance(inner, list) else config
    return {**config, path[0]: _map_list(inner, path[1:], change)} if isinstance(inner, dict) else config


def seal(config: dict[str, Any]) -> dict[str, Any]:
    """What a device keeps (simulator_core.startup.lab_state), safe to send and store."""
    for kind in _KINDS:
        config = _map_list(config, kind.path, lambda entries: [_seal_entry(kind, e) for e in entries])
    return config


def seal_canvas(canvas: Any) -> Any:
    """A saved lab's canvas document with every device's config sealed."""
    nodes = canvas.get("nodes") if isinstance(canvas, dict) else None
    if not isinstance(nodes, list):
        return canvas

    def sealed(node: Any) -> Any:
        data = node.get("data") if isinstance(node, dict) else None
        config = data.get("config") if isinstance(data, dict) else None
        return {**node, "data": {**data, "config": seal(config)}} if isinstance(config, dict) else node

    return {**canvas, "nodes": [sealed(n) for n in nodes]}


def unseal(config: Any) -> tuple[Any, list[str]]:
    """(the config for the simulator, a message for every entry that can't be read)."""
    if not isinstance(config, dict):
        return config, []
    errors: list[str] = []

    def change(kind: _Kind, entries: list) -> list:
        kept = []
        for entry in entries:
            opened = _unseal_entry(kind, entry) if isinstance(entry, dict) else entry
            if opened is None:
                what = "password" if kind.secrets == ("password_hash",) else "key"
                errors.append(f"{kind.label} {str(entry.get(kind.name) or '?')[:32]}: its saved {what} can't be "
                              f"read, {kind.again}")
            else:
                kept.append(opened)
        return kept

    for kind in _KINDS:
        config = _map_list(config, kind.path, lambda entries: change(kind, entries))
    return config, errors


__all__ = ["seal", "seal_canvas", "unseal"]
