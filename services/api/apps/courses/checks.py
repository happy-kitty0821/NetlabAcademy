"""
apps.courses.checks
~~~~~~~~~~~~~~~~~~~
Automatic checks on a lab assignment.

An instructor lists checks on the assignment, each worth some points:

  ping     — a device can (or can't) reach an address or name
  show     — a "show ..." command's output on a device contains (or lacks) text
  config   — a router's or switch's running-config has (or lacks) a line
  address  — a PC or server has an address (and default gateway)

A check names a device by its id in the starting lab; students' labs are
copies of it, so the id stays the same even if they rename the device.

Checks run on the student's *saved* lab: the server starts it the way
Start does (routers and switches with what ``write memory`` saved, PCs
with their address), runs every check, and throws the lab away.  So the
result is the same every time, and the instructor can run it again.
"""

from __future__ import annotations

import ipaddress
import re
import uuid
from typing import Any

from rest_framework import serializers

from apps.labs.services import simulation_adapter as adapter

KINDS = ("ping", "show", "config", "address")
MAX_CHECKS = 50
MAX_TEXT = 200

# What each kind expects; the first value is the default.
EXPECT = {
    "ping": ("reach", "fail"),
    "show": ("contains", "absent"),
    "config": ("present", "absent"),
    "address": ("set",),
}


# ── Starting-lab devices ─────────────────────────────────────────────────────

def canvas_devices(canvas: dict | None) -> list[dict[str, str]]:
    """The devices of a saved canvas: id, hostname and model."""
    devices = []
    for node in (canvas or {}).get("nodes", []) or []:
        data = node.get("data") or {}
        if not node.get("id"):
            continue
        devices.append({
            "id": str(node["id"]),
            "hostname": str(data.get("hostname") or node["id"]),
            "model": str(data.get("model") or "host"),
        })
    return devices


# ── Validation ───────────────────────────────────────────────────────────────

def _text(raw: dict, key: str, label: str, required: bool = True) -> str:
    value = raw.get(key)
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise serializers.ValidationError(f"{label} is required.")
    if len(value) > MAX_TEXT:
        raise serializers.ValidationError(f"{label} can be at most {MAX_TEXT} characters.")
    return value


def clean_check(raw: Any, devices: dict[str, dict[str, str]]) -> dict[str, Any]:
    """One check as the instructor sent it → its stored form (or an error)."""
    if not isinstance(raw, dict):
        raise serializers.ValidationError("Each check must be an object.")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise serializers.ValidationError(f"Choose a kind of check ({', '.join(KINDS)}).")
    device_id = str(raw.get("device") or "")
    device = devices.get(device_id)
    if device is None:
        raise serializers.ValidationError("Choose a device from the starting lab.")
    try:
        points = int(raw.get("points", 1))
    except (TypeError, ValueError):
        raise serializers.ValidationError("Points must be a whole number.") from None
    if not 1 <= points <= 100:
        raise serializers.ValidationError("Points must be between 1 and 100.")
    expect = raw.get("expect") or EXPECT[kind][0]
    if expect not in EXPECT[kind]:
        raise serializers.ValidationError(f"Expect one of: {', '.join(EXPECT[kind])}.")
    check_id = str(raw.get("id") or "") or uuid.uuid4().hex[:12]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", check_id):
        raise serializers.ValidationError("Invalid check id.")

    check: dict[str, Any] = {
        "id": check_id, "kind": kind, "device": device_id, "points": points,
        "expect": expect, "label": _text(raw, "label", "The label", required=False),
    }
    is_host = device["model"] == "host"
    if kind == "ping":
        target = _text(raw, "target", "The address or name to ping")
        if not re.fullmatch(r"[A-Za-z0-9.\-]+", target):
            raise serializers.ValidationError("Ping an IPv4 address or a host name.")
        check["target"] = target
    elif kind == "show":
        if is_host:
            raise serializers.ValidationError("A show check needs a router or switch.")
        command = " ".join(_text(raw, "command", "The command").split())
        if not command.lower().startswith(("show ", "sh ")):
            raise serializers.ValidationError('The command must be a "show" command.')
        check["command"] = command
        check["text"] = _text(raw, "text", "The text to look for")
    elif kind == "config":
        if is_host:
            raise serializers.ValidationError("A configuration check needs a router or switch.")
        check["line"] = " ".join(_text(raw, "line", "The configuration line").split())
    elif kind == "address":
        if not is_host:
            raise serializers.ValidationError("An address check needs a PC or server.")
        address = _text(raw, "address", "The address")
        try:
            iface = ipaddress.IPv4Interface(address)
        except ValueError:
            raise serializers.ValidationError(
                "Give the address with its prefix, e.g. 192.168.1.10/24.") from None
        if "/" not in address:
            raise serializers.ValidationError(
                "Give the address with its prefix, e.g. 192.168.1.10/24.")
        check["address"] = str(iface)
        gateway = _text(raw, "gateway", "The gateway", required=False)
        if gateway:
            try:
                gateway = str(ipaddress.IPv4Address(gateway))
            except ValueError:
                raise serializers.ValidationError("The gateway must be an IPv4 address.") from None
        check["gateway"] = gateway
    return check


def clean_checks(raw: Any, canvas: dict | None) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise serializers.ValidationError("Checks must be a list.")
    if len(raw) > MAX_CHECKS:
        raise serializers.ValidationError(f"An assignment can have at most {MAX_CHECKS} checks.")
    devices = {d["id"]: d for d in canvas_devices(canvas)}
    cleaned, seen = [], set()
    for n, item in enumerate(raw, start=1):
        try:
            check = clean_check(item, devices)
        except serializers.ValidationError as exc:
            detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            raise serializers.ValidationError(f"Check {n}: {detail}") from None
        if check["id"] in seen:
            check["id"] = uuid.uuid4().hex[:12]
        seen.add(check["id"])
        cleaned.append(check)
    return cleaned


# ── Descriptions ─────────────────────────────────────────────────────────────

def describe(check: dict, hostnames: dict[str, str]) -> str:
    """What the check looks for, in words (used when it has no label)."""
    name = hostnames.get(check["device"], check["device"])
    kind, expect = check["kind"], check.get("expect")
    if kind == "ping":
        verb = "can ping" if expect == "reach" else "can't ping"
        return f"{name} {verb} {check['target']}"
    if kind == "show":
        verb = "shows" if expect == "contains" else "doesn't show"
        return f"“{check['command']}” on {name} {verb} “{check['text']}”"
    if kind == "config":
        verb = "has" if expect == "present" else "doesn't have"
        return f"{name}'s configuration {verb} “{check['line']}”"
    text = f"{name} has address {check['address']}"
    if check.get("gateway"):
        text += f" and gateway {check['gateway']}"
    return text


def public_checks(checks: list[dict], canvas: dict | None) -> list[dict[str, Any]]:
    """What a student sees of the checks: the label (or description) and points."""
    hostnames = {d["id"]: d["hostname"] for d in canvas_devices(canvas)}
    return [{"id": c["id"], "label": c.get("label") or describe(c, hostnames),
             "points": c["points"]} for c in checks]


# ── Saved canvas → lab document ──────────────────────────────────────────────

class LabError(Exception):
    """The saved lab can't be started (shown to the student)."""


def lab_document(canvas: dict | None) -> dict[str, Any]:
    """
    A saved workspace canvas as the topology document Start sends
    (the web app's convertFlowToTopology): each device with its saved
    state, each cable between the ports chosen for it.
    """
    nodes, links = [], []
    for node in (canvas or {}).get("nodes", []) or []:
        data = node.get("data") or {}
        node_id = str(node.get("id") or "")
        if not node_id:
            continue
        model = data.get("model") or "host"
        first: dict[str, Any] = {"name": "eth0" if model == "host" else "Gi0/0"}
        ip = str(data.get("ip") or "").strip()
        if "/" in ip:
            first["ip"] = ip
        if data.get("gateway"):
            first["gateway"] = str(data["gateway"]).strip()
        if data.get("dns") and model == "host":
            first["dns"] = str(data["dns"]).strip()
        doc_node: dict[str, Any] = {
            "id": node_id, "model": model,
            "hostname": data.get("hostname") or node_id,
            "catalogId": data.get("catalogId"),
            "interfaces": [first],
        }
        if data.get("config"):
            doc_node["config"] = data["config"]
        if data.get("dhcp") and model == "host":
            doc_node["dhcp"] = True
        nodes.append(doc_node)
    if not nodes:
        raise LabError("The lab has no devices.")
    names = {n["id"]: n["hostname"] for n in nodes}
    for edge in (canvas or {}).get("edges", []) or []:
        data = edge.get("data") or {}
        source, target = str(edge.get("source") or ""), str(edge.get("target") or "")
        if source not in names or target not in names:
            continue
        if not data.get("ifaceA") or not data.get("ifaceB"):
            raise LabError(f"The cable between {names[source]} and {names[target]} has no ports. "
                           "Open the lab in the workspace and save it again.")
        links.append({
            "id": str(edge.get("id") or uuid.uuid4().hex),
            "device_a": source, "interface_a": str(data["ifaceA"]),
            "device_b": target, "interface_b": str(data["ifaceB"]),
        })
    return {"nodes": nodes, "links": links}


# ── Running ──────────────────────────────────────────────────────────────────

_SUCCESS = re.compile(r"Success rate is (\d+) percent \((\d+)/(\d+)\)")


def _first_error(output: str) -> str:
    line = next((l.strip() for l in output.splitlines() if l.strip().startswith("%")), "")
    return line.lstrip("% ").strip()


def _run_one(session, check: dict, models: dict[str, str], hostnames: dict[str, str]) -> tuple[bool, str]:
    device = check["device"]
    if device not in models:
        return False, f"{hostnames.get(device, 'The device')} is not in the lab."
    kind, expect = check["kind"], check.get("expect")
    if kind == "ping":
        out = adapter.run_device_command(session, device, f"ping {check['target']}")
        m = _SUCCESS.search(out)
        received, sent = (int(m.group(2)), int(m.group(3))) if m else (0, 0)
        if m:
            detail = f"{received} of {sent} replies"
        else:
            detail = _first_error(out) or "No reply"
        return (received > 0) == (expect == "reach"), detail
    if kind == "show":
        out = adapter.run_device_command(session, device, check["command"])
        if out.lstrip().startswith("% Invalid") or out.lstrip().startswith("% Incomplete"):
            return False, "The command isn't valid on this device."
        found = check["text"].lower() in out.lower()
        return found == (expect == "contains"), "Found" if found else "Not found"
    if kind == "config":
        out = adapter.run_device_command(session, device, "show running-config")
        wanted = " ".join(check["line"].split()).lower()
        lines = {" ".join(l.split()).lower() for l in out.splitlines()}
        found = wanted in lines
        return found == (expect == "present"), "Line found" if found else "Line not found"
    # address
    state = adapter.get_device_state(session, device)
    iface = next(iter(state.get("interfaces", {}).values()), {})
    have_ip, have_gw = iface.get("ip"), iface.get("gateway")
    ok = have_ip == check["address"] and (not check.get("gateway") or have_gw == check["gateway"])
    detail = f"Address {have_ip or 'not set'}"
    if check.get("gateway"):
        detail += f", gateway {have_gw or 'not set'}"
    return ok, detail


def run_checks(checks: list[dict], canvas: dict | None,
               starter: dict | None = None) -> dict[str, Any]:
    """
    Start the saved lab and run every check.  Returns
    ``{"results": [{id, passed, earned, detail}], "score", "total", "error"}``;
    ``error`` is set (and every check failed) when the lab can't start.
    Devices the student deleted are named as in the *starter* lab.
    """
    total = sum(c["points"] for c in checks)
    hostnames = {d["id"]: d["hostname"] for d in canvas_devices(starter)}
    hostnames.update({d["id"]: d["hostname"] for d in canvas_devices(canvas)})
    try:
        session = adapter.boot_lab(lab_document(canvas))
    except Exception as exc:  # LabError, or the simulator refusing the topology
        message = str(exc) or "The lab couldn't be started."
        return {"results": [{"id": c["id"], "passed": False, "earned": 0, "detail": message}
                            for c in checks],
                "score": 0, "total": total, "error": message}
    models = adapter.device_models(session)
    results, score = [], 0
    for check in checks:
        try:
            passed, detail = _run_one(session, check, models, hostnames)
        except Exception:  # one broken check must not hide the others
            passed, detail = False, "This check couldn't run."
        earned = check["points"] if passed else 0
        score += earned
        results.append({"id": check["id"], "passed": passed, "earned": earned, "detail": detail})
    return {"results": results, "score": score, "total": total, "error": ""}
