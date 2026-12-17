"""
apps.exams.blueprints
~~~~~~~~~~~~~~~~~~~~~
The certification blueprints questions are tagged with, as data.

A question stores the blueprint's id and the domain's id ("ccna-2.0" and
"3").  When Cisco revises a blueprint, add a new entry with a new id and
leave the old one alone: questions and past results refer to it.

The domains and weights come from PROJECT_SPEC.md section 1.3.  ``weight`` is
None where the spec doesn't record one.
"""

from __future__ import annotations

BLUEPRINTS: list[dict] = [
    {
        "id": "ccna-2.0",
        "name": "CCNA 200-301 v2.0",
        "domains": [
            {"id": "1", "name": "Network Infrastructure and Connectivity", "weight": 25},
            {"id": "2", "name": "Switching and Network Access", "weight": 25},
            {"id": "3", "name": "IP Routing", "weight": 20},
            {"id": "4", "name": "Network Services and Security", "weight": 20},
            {"id": "5", "name": "AI and Network Operations and Management", "weight": 10},
        ],
    },
    {
        "id": "encor-1.2",
        "name": "CCNP ENCOR 350-401 v1.2",
        "domains": [
            {"id": "1", "name": "Architecture", "weight": None},
            {"id": "2", "name": "Virtualization", "weight": None},
            {"id": "3", "name": "Infrastructure", "weight": None},
            {"id": "4", "name": "Network Assurance", "weight": None},
            {"id": "5", "name": "Security", "weight": None},
            {"id": "6", "name": "Automation and AI", "weight": None},
        ],
    },
    {
        "id": "spcor",
        "name": "CCNP SPCOR 350-501",
        "domains": [
            {"id": "1", "name": "Architecture", "weight": None},
            {"id": "2", "name": "Networking", "weight": None},
            {"id": "3", "name": "MPLS and Segment Routing", "weight": None},
            {"id": "4", "name": "Services", "weight": None},
            {"id": "5", "name": "Automation and Assurance", "weight": None},
        ],
    },
]

_DOMAINS = {(b["id"], d["id"]): d["name"] for b in BLUEPRINTS for d in b["domains"]}
TRACK_IDS = {b["id"] for b in BLUEPRINTS}


def domain_name(track: str, domain: str) -> str:
    return _DOMAINS.get((track, domain), "")


def domain_weights(track: str) -> dict[str, int]:
    """{domain id: weight}, or {} for a blueprint whose weights aren't recorded."""
    for b in BLUEPRINTS:
        if b["id"] == track and all(d["weight"] for d in b["domains"]):
            return {d["id"]: d["weight"] for d in b["domains"]}
    return {}


def is_domain(track: str, domain: str) -> bool:
    return (track, domain) in _DOMAINS
