"""
C2 — Deterministic synthetic citizen profile scenario generator with outlier evolution.

Provides:
  - generate_profile(seed, pass_index, cohort) : generate one profile
  - generate_batch(seed, pass_index, n, cohort) : generate n profiles
  - Cohort enum                                  : COMMON (70%) | TAIL (30%)

Design principles:
  - Fully deterministic: same (seed, pass_index, cohort) → same profile bytes.
  - Outlier evolution: mutation strength and outlier-field selection increase with
    pass_index so successive passes produce wider variation.
  - Common vs tail cohort: COMMON uses central-value defaults; TAIL uses
    tail-case field values drawn from schema enum extents and boundary ranges.
  - Mutation operators: field-swap, extremum-bias, null-flip, rare-value-inject,
    and skew-shift — each controlled by pass-index-weighted probability.
  - All generated profiles carry synthetic: True and pass schema validation.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Cohort
# ---------------------------------------------------------------------------


class Cohort(Enum):
    """Coverage tier for generated profiles."""
    #: Central-case profiles — common demographic values, stable edge attributes.
    COMMON = "common"
    #: Tail-case profiles — boundary values, rare enums, edge outliers.
    TAIL = "tail"


# ---------------------------------------------------------------------------
# Mutation operators
# ---------------------------------------------------------------------------

# Pre-defined name atoms for generation
_GIVEN_NAMES = [
    "Alice", "Bob", "Carol", "David", "Elena", "Frank", "Grace", "Henry",
    "Iris", "James", "Karen", "Leo", "Maya", "Nathan", "Olivia", "Paul",
    "Quinn", "Rachel", "Sam", "Tara", "Uma", "Victor", "Wendy", "Xander",
    "Yara", "Zoe", "Aaron", "Bianca", "Carlos", "Diana", "Evan", "Fatima",
]
_FAMILY_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller",
    "Davis", "Rodriguez", "Martinez", "Hernandez", "Lopez", "Gonzalez",
    "Wilson", "Anderson", "Thomas", "Taylor", "Moore", "Jackson", "Martin",
    "Lee", "Perez", "Thompson", "White", "Harris", "Sanchez", "Clark",
    "Ramirez", "Lewis", "Robinson", "Walker", "Young", "Allen", "King",
    "Wright", "Scott", "Torres", "Nguyen", "Hill", "Flores", "Green",
]
_MIDDLE_NAMES = [
    "Marie", "James", "Lynn", "Rose", "Claire", "Alex", "Morgan", "Taylor",
    "Jordan", "Casey", "Riley", "Quinn", "Avery", "Reese", "Drew", "Sage",
]
_SUFFIXES = ["", "", "", "Jr.", "Sr.", "II", "III", "IV", "PhD", "MD", "Esq."]

_AGE_GROUPS = [
    "under_18", "18_24", "25_34", "35_44", "45_54", "55_64", "65_74", "75_plus",
]
_GENDERS = ["male", "female", "non-binary", "prefer_not_to_say", "other"]
_NATIONALITIES = [
    "US", "CA", "GB", "AU", "DE", "FR", "MX", "BR", "IN", "JP", "NG", "KE",
    "ZA", "AE", "SG", "NZ", "IE", "NL", "SE", "NO",
]
_LANGUAGES = [
    "en", "en-US", "es", "es-MX", "fr", "de", "pt", "pt-BR", "zh", "yue",
    "ja", "ko", "ar", "hi", "bn", "ta", "te", "mr", "pa", "ur",
]
_OCCUPATIONS = [
    "Software Engineer", "Teacher", "Nurse", "Farmer", "Chef", "Police Officer",
    "Firefighter", "Accountant", "Lawyer", "Doctor", "Retail Associate",
    "Mechanic", "Driver", "Writer", "Artist", "Scientist", "Technician",
    "Manager", "Clerk", "Consultant", "Analyst", "Administrator", "Specialist",
    "Coordinator", "Engineer", "Developer", "Designer", "Researcher", "Counselor",
    "Therapist", "Pharmacist", "Veterinarian", "Architect", "Journalist",
]
_RELATIONSHIPS = [
    "head", "spouse", "child", "parent", "sibling", "other_dependent", "non_related",
]
_JURISDICTIONS = [
    "US-AL", "US-AK", "US-AZ", "US-AR", "US-CA", "US-CO", "US-CT", "US-DE",
    "US-FL", "US-GA", "US-HI", "US-ID", "US-IL", "US-IN", "US-IA", "US-KS",
    "US-KY", "US-LA", "US-ME", "US-MD", "US-MA", "US-MI", "US-MN", "US-MS",
    "US-MO", "US-MT", "US-NE", "US-NV", "US-NH", "US-NJ", "US-NM", "US-NY",
    "US-NC", "US-ND", "US-OH", "US-OK", "US-OR", "US-PA", "US-RI", "US-SC",
    "US-TN", "US-TX", "US-UT", "US-VT", "US-VA", "US-WA", "US-WV", "US-WI",
    "US-WY", "US-DC", "GB-ENG", "GB-SCT", "GB-WLS", "GB-NIR", "CA-ON", "CA-QC",
]
_ID_TYPES = ["ssn", "nin", "drivers_license", "passport", "voter_id", "other"]
_STATUSES = ["active", "inactive", "archived", "redacted"]
_TAGS_POOL = [
    "civic_participant", "urban", "rural", "suburban", "veteran", "student",
    "senior", "youth", "worker", "remote", "immigrant", "native_born",
    "low_income", "middle_income", "high_income", "homeowner", "renter",
    "registered_voter", "primary_voter", "general_voter", "non_voter",
    "first_time_buyer", "small_business", "non_profit_volunteer",
]


# ---------------------------------------------------------------------------
# Seeded RNG helpers
# ---------------------------------------------------------------------------


def _make_rng(seed: int, pass_index: int, salt: str = "") -> tuple[Any, int]:
    """
    Build a deterministic seeded RNG from (seed, pass_index, salt).

    The hash mixes seed and pass_index so that the same seed at different
    pass_indices produces different sequences (evolution across passes).
    """
    raw = f"{seed}:{pass_index}:{salt}".encode("utf-8")
    h = hashlib.sha256(raw).digest()
    # Use first 8 bytes as a large int, take mod for initial state
    state = int.from_bytes(h[:8], "big") % (2**31)
    rng = _SeededRandom(state)
    return rng, state


class _SeededRandom:
    """Minimal deterministic linear congruential generator for reproducibility."""

    # Parameters from Numerical Recipes
    _a = 1664525
    _c = 1013904223
    _m = 2**32

    def __init__(self, seed: int):
        self._state = seed & (self._m - 1)

    def randint(self, lo: int, hi: int) -> int:
        self._state = (self._a * self._state + self._c) % self._m
        return lo + (self._state % (hi - lo + 1))

    def choice(self, seq: list[Any]) -> Any:
        return seq[self.randint(0, len(seq) - 1)]

    def shuffle(self, seq: list[Any]) -> None:
        for i in range(len(seq) - 1, 0, -1):
            j = self.randint(0, i)
            seq[i], seq[j] = seq[j], seq[i]

    def weighted_choice(self, items: list[Any], weights: list[float]) -> Any:
        """Choose item with given weights (weights need not sum to 1)."""
        total = sum(weights)
        r = self.randint(0, total * 10000 - 1) / 10000.0
        cumulative = 0.0
        for item, w in zip(items, weights):
            cumulative += w
            if r <= cumulative:
                return item
        return items[-1]


# ---------------------------------------------------------------------------
# Mutation operators
# ---------------------------------------------------------------------------


def _mutate_field_swap(rng: _SeededRandom, profile: dict, strength: float) -> None:
    """Swap two top-level optional fields (presence flip)."""
    if rng.randint(1, 100) / 100.0 > strength:
        return
    optionals = ["profile_name", "demographics", "contact", "government_ids",
                 "edge_attributes", "tags"]
    present = [k for k in optionals if k in profile]
    if len(present) >= 2 and rng.randint(1, 100) / 100.0 < 0.4:
        profile.pop(rng.choice(present), None)


def _mutate_null_flip(rng: _SeededRandom, profile: dict, strength: float) -> None:
    """Add or remove an optional field to simulate sparse/dense records."""
    if rng.randint(1, 100) / 100.0 > strength:
        return
    optionals = ["profile_name", "demographics", "contact", "government_ids",
                 "edge_attributes", "tags"]
    if rng.randint(1, 100) / 100.0 < 0.5:
        # Add a missing optional field with a sensible default
        key = rng.choice(optionals)
        if key not in profile:
            if key == "tags":
                profile[key] = [rng.choice(_TAGS_POOL)]
            elif key == "edge_attributes":
                profile[key] = {
                    "jurisdiction_codes": [rng.choice(_JURISDICTIONS)]
                }
    else:
        # Remove a present optional field
        present = [k for k in optionals if k in profile]
        if present and rng.randint(1, 100) / 100.0 < 0.3:
            profile.pop(rng.choice(present), None)


def _mutate_skew_shift(rng: _SeededRandom, profile: dict, strength: float) -> None:
    """Shift a numeric or enum field toward extreme/rare values (outlier bias)."""
    if rng.randint(1, 100) / 100.0 > strength:
        return
    demos = profile.get("demographics")
    if not demos:
        return
    field = rng.choice(["age_group", "gender", "preferred_language"])
    if field == "age_group":
        # Bias toward under_18 or 75_plus in tail
        demos["age_group"] = rng.weighted_choice(
            _AGE_GROUPS, [0.15, 0.1, 0.1, 0.1, 0.1, 0.1, 0.15, 0.2]
        )
    elif field == "gender":
        demos["gender"] = rng.weighted_choice(
            _GENDERS, [0.2, 0.2, 0.05, 0.05, 0.5]
        )
    elif field == "preferred_language":
        demos["preferred_language"] = rng.weighted_choice(
            _LANGUAGES,
            [0.15, 0.10, 0.08, 0.05, 0.07, 0.06, 0.05, 0.05, 0.06, 0.04,
             0.04, 0.04, 0.04, 0.03, 0.03, 0.02, 0.02, 0.02, 0.03, 0.02],
        )


def _mutate_extremum_bias(rng: _SeededRandom, profile: dict, strength: float) -> None:
    """Push demographics to absolute boundary extremes at high evolution passes."""
    if rng.randint(1, 100) / 100.0 > strength:
        return
    demos = profile.get("demographics")
    if not demos:
        return
    target = rng.randint(1, 3)
    if target == 1:
        # Force youngest or oldest bucket
        demos["age_group"] = rng.choice(["under_18", "75_plus"])
    elif target == 2:
        # Force rare status values
        profile["status"] = rng.choice(["archived", "redacted"])
    else:
        # Force rare nationality (non-US)
        demos["nationality"] = rng.choice(
            ["NG", "KE", "ZA", "AE", "SG", "NZ", "IE", "NL", "SE", "NO"]
        )


def _mutate_multi_jurisdiction(rng: _SeededRandom, profile: dict, strength: float) -> None:
    """Add multiple jurisdiction codes to widen outlier swath breadth."""
    if rng.randint(1, 100) / 100.0 > strength:
        return
    edge = profile.get("edge_attributes")
    if not edge:
        edge = {}
        profile["edge_attributes"] = edge
    existing = set(edge.get("jurisdiction_codes", []))
    pool = [j for j in _JURISDICTIONS if j not in existing]
    count = rng.randint(1, min(4, len(pool)))
    for _ in range(count):
        if not pool:
            break
        idx = rng.randint(0, len(pool) - 1)
        existing.add(pool.pop(idx))
    edge["jurisdiction_codes"] = sorted(existing)


def _mutate_rare_value_inject(rng: _SeededRandom, profile: dict, strength: float) -> None:
    """Inject a rare enum value or unusual combination into edge_attributes."""
    if rng.randint(1, 100) / 100.0 > strength:
        return
    edge = profile.get("edge_attributes")
    if not edge:
        edge = {}
        profile["edge_attributes"] = edge
    mutation = rng.randint(1, 5)
    if mutation == 1:
        edge["relationship_to_head"] = rng.choice(["other_dependent", "non_related"])
    elif mutation == 2:
        edge["jurisdiction_codes"] = [
            rng.choice(["US-AK", "US-WY", "US-VT", "US-DC", "GB-NIR"])
        ]
    elif mutation == 3:
        # Generate unique enrollment IDs (schema requires uniqueItems)
        ids = []
        seen = set()
        for _ in range(5):  # try up to 5 times to get unique
            nid = f"prog-{rng.randint(1000, 9999)}"
            if nid not in seen:
                seen.add(nid)
                ids.append(nid)
            if len(ids) >= rng.randint(1, 3):
                break
        edge["enrollment_ids"] = ids
    elif mutation == 4:
        edge["linked_profile_ids"] = [
            str(uuid.UUID(int=rng.randint(0, 2**128 - 1), version=4))
            for _ in range(rng.randint(2, 5))
        ]
    else:
        # Extra-large tag set — assign to profile["tags"], not jurisdiction_codes
        tags = list(_TAGS_POOL)
        rng.shuffle(tags)
        profile["tags"] = tags[: rng.randint(1, 5)]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Deterministic epoch for created_at timestamps and DOB calculations.
# Avoids any wall-clock dependency.
_DETERMINISTIC_EPOCH = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Profile generation core
# ---------------------------------------------------------------------------


def _dedupe_list_preserve_order(values: list[Any]) -> list[Any]:
    """Return values with duplicates removed, preserving first-seen order."""
    seen: set[Any] = set()
    out: list[Any] = []
    for v in values:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _enforce_unique_items_constraints(profile: dict[str, Any]) -> None:
    """Normalize schema uniqueItems arrays to deterministic, duplicate-free lists."""
    if "tags" in profile and isinstance(profile["tags"], list):
        profile["tags"] = _dedupe_list_preserve_order(profile["tags"])

    edge = profile.get("edge_attributes")
    if isinstance(edge, dict):
        for key in ("linked_profile_ids", "enrollment_ids", "jurisdiction_codes"):
            if key in edge and isinstance(edge[key], list):
                edge[key] = _dedupe_list_preserve_order(edge[key])


def _base_dob(rng: _SeededRandom, cohort: Cohort) -> tuple[str, str]:
    """Return (date_of_birth_str, age_group_str)."""
    if cohort == Cohort.COMMON:
        # Peak at 25-54 working-age
        weights = [0.05, 0.15, 0.25, 0.25, 0.20, 0.08, 0.02, 0.00]
    else:
        # Flat — include under-18 and 75_plus
        weights = [0.18, 0.12, 0.15, 0.15, 0.12, 0.10, 0.10, 0.08]
    age_group = rng.weighted_choice(_AGE_GROUPS, weights)

    age_map = {
        "under_18": (0, 17),
        "18_24": (18, 24),
        "25_34": (25, 34),
        "35_44": (35, 44),
        "45_54": (45, 54),
        "55_64": (55, 64),
        "65_74": (65, 74),
        "75_plus": (75, 90),
    }
    lo, hi = age_map[age_group]
    approx_days = rng.randint(lo * 365, hi * 365)
    dob = _DETERMINISTIC_EPOCH.date() - timedelta(days=approx_days + rng.randint(0, 364))
    return dob.isoformat(), age_group


def _build_profile(
    seed: int,
    pass_index: int,
    cohort: Cohort,
    index: int,
) -> dict[str, Any]:
    """
    Core profile builder — deterministic from (seed, pass_index, cohort, index).

    Mutation strength scales with pass_index so later passes produce more
    divergent profiles.  Cohort controls base-distribution skew.
    """
    rng, _ = _make_rng(seed, pass_index, salt=f"base:{index}")
    mut_rng, _ = _make_rng(seed, pass_index, salt=f"mut:{index}")

    profile_id = str(uuid.UUID(int=rng.randint(0, 2**128 - 1), version=4))
    # Deterministic epoch anchor: 2026-01-01T00:00:00Z + seeded offset (up to 90 days)
    created_offset_days = rng.randint(0, 90)
    created_offset_secs = rng.randint(0, 86399)
    created = (
        _DETERMINISTIC_EPOCH
        + timedelta(days=created_offset_days, seconds=created_offset_secs)
    ).isoformat()

    # Name
    profile: dict[str, Any] = {
        "profile_id": profile_id,
        "schema_version": "1.0.0",
        "synthetic": True,
        "created_at": created,
    }

    # Mutation strength: 0 at pass_index 0, grows to 0.9 at pass_index 7+
    strength = min(pass_index / 8.0, 0.9)

    # Profile name
    profile["profile_name"] = {
        "given": rng.choice(_GIVEN_NAMES),
        "family": rng.choice(_FAMILY_NAMES),
    }
    if rng.randint(1, 100) / 100.0 < 0.35:
        profile["profile_name"]["middle"] = [rng.choice(_MIDDLE_NAMES)]
    suffix = rng.choice(_SUFFIXES)
    if suffix:  # only add if non-empty
        profile["profile_name"]["suffix"] = suffix

    # Demographics
    dob_str, age_group = _base_dob(rng, cohort)
    profile["demographics"] = {"date_of_birth": dob_str, "age_group": age_group}

    if cohort == Cohort.COMMON:
        gender_w = [0.48, 0.48, 0.02, 0.01, 0.01]
        nat_w = [0.60, 0.08, 0.06, 0.05, 0.03, 0.03, 0.03, 0.02,
                 0.02, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01,
                 0.01, 0.00, 0.00, 0.00]
    else:
        gender_w = [0.30, 0.30, 0.15, 0.10, 0.15]
        nat_w = [0.10] * len(_NATIONALITIES)

    profile["demographics"]["gender"] = rng.weighted_choice(_GENDERS, gender_w)
    profile["demographics"]["nationality"] = rng.weighted_choice(_NATIONALITIES, nat_w)
    profile["demographics"]["preferred_language"] = rng.choice(_LANGUAGES)
    if rng.randint(1, 100) / 100.0 < 0.70:
        profile["demographics"]["occupation"] = rng.choice(_OCCUPATIONS)

    # Contact
    given = profile["profile_name"]["given"].lower()
    family = profile["profile_name"]["family"].lower()
    email_domain = rng.choice(["synthetic.example.org", "synthetic.test", "example.gov"])
    profile["contact"] = {
        "email": f"{given}.{family}.{rng.randint(1,9999)}@{email_domain}",
        "phone": {"mobile": f"+1{rng.randint(200,999)}{rng.randint(1000000,9999999)}"},
    }
    if rng.randint(1, 100) / 100.0 < 0.65:
        profile["contact"]["address"] = {
            "street_line1": f"{rng.randint(1,9999)} {rng.choice(['Main','Oak','Elm','Pine','Cedar'])} {rng.choice(['St','Ave','Blvd','Rd','Ln'])}",
            "city": rng.choice(["Springfield", "Riverside", "Georgetown", "Fairview", "Madison"]),
            "state": rng.choice(["IL", "CA", "TX", "NY", "FL", "PA", "OH", "GA"]),
            "postal_code": f"{rng.randint(10000, 99999)}",
            "country": "US",
        }

    # Government IDs
    id_type = rng.choice(_ID_TYPES)
    masked_val = f"****-****-{rng.randint(1000, 9999)}"
    profile["government_ids"] = {
        "national_id": {"id_type": id_type, "value": masked_val, "masked": True}
    }

    # Edge attributes
    edge: dict[str, Any] = {
        "jurisdiction_codes": [rng.choice(_JURISDICTIONS)]
    }
    if cohort == Cohort.TAIL:
        # TAIL more likely to have complex household structures
        if rng.randint(1, 100) / 100.0 < 0.4:
            edge["household_id"] = str(uuid.UUID(int=rng.randint(0, 2**128 - 1), version=4))
            edge["relationship_to_head"] = rng.choice(
                ["child", "parent", "sibling", "other_dependent", "non_related"]
            )
        if rng.randint(1, 100) / 100.0 < 0.5:
            pool = ["prog-001", "prog-002", "prog-003"] + [f"prog-{rng.randint(100, 999)}" for _ in range(3)]
            count = rng.randint(1, 3)
            # Deduplicate while preserving order
            seen: set[str] = set()
            ids = []
            for pid in pool:
                if pid not in seen:
                    seen.add(pid)
                    ids.append(pid)
                if len(ids) >= count:
                    break
            edge["enrollment_ids"] = ids
    else:
        if rng.randint(1, 100) / 100.0 < 0.3:
            edge["household_id"] = str(uuid.UUID(int=rng.randint(0, 2**128 - 1), version=4))
            edge["relationship_to_head"] = rng.choice(["head", "spouse"])

    profile["edge_attributes"] = edge

    # Tags
    if rng.randint(1, 100) / 100.0 < 0.75:
        tags_pool = list(_TAGS_POOL)
        mut_rng.shuffle(tags_pool)
        profile["tags"] = tags_pool[: rng.randint(1, 5)]

    # Status
    status_w = [0.70, 0.15, 0.10, 0.05] if cohort == Cohort.COMMON else [0.40, 0.20, 0.20, 0.20]
    profile["status"] = rng.weighted_choice(_STATUSES, status_w)

    # Apply mutations — strength scales with pass_index
    _mutate_field_swap(mut_rng, profile, strength)
    _mutate_null_flip(mut_rng, profile, strength)
    _mutate_skew_shift(mut_rng, profile, strength)
    _mutate_extremum_bias(mut_rng, profile, strength)
    _mutate_multi_jurisdiction(mut_rng, profile, strength)
    _mutate_rare_value_inject(mut_rng, profile, strength)

    # Enforce schema uniqueItems constraints post-mutation.
    _enforce_unique_items_constraints(profile)

    return profile


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def generate_profile(
    seed: int,
    pass_index: int,
    cohort: Cohort,
    index: int = 0,
) -> dict[str, Any]:
    """
    Generate a single deterministic synthetic citizen profile.

    Parameters
    ----------
    seed : int
        Master seed. Same seed + pass_index + cohort + index → identical output.
    pass_index : int
        Evolution pass index. Higher values → stronger mutation strength and
        wider variation across profile fields.
    cohort : Cohort
        COMMON (70% central-case values) or TAIL (30% boundary/rare values).
    index : int, default 0
        Position of this profile within the batch. Different indices produce
        different profile_ids and field values even at the same seed/pass.

    Returns
    -------
    dict
        A valid synthetic citizen profile dict.
    """
    return _build_profile(seed, pass_index, cohort, index)


def generate_batch(
    seed: int,
    pass_index: int,
    n: int,
    cohort: Cohort | None = None,
) -> list[dict[str, Any]]:
    """
    Generate ``n`` deterministic synthetic profiles.

    Parameters
    ----------
    seed : int
        Master seed.
    pass_index : int
        Evolution pass index.
    n : int
        Number of profiles to generate.
    cohort : Cohort or None, default None
        If None, each profile's cohort is randomly selected (70% COMMON,
        30% TAIL) using an internal RNG derived from the seed/pass.

    Returns
    -------
    list[dict]
        List of ``n`` profile dicts.
    """
    if cohort is not None:
        return [_build_profile(seed, pass_index, cohort, i) for i in range(n)]

    # Random cohort assignment per index, seeded deterministically
    cohort_rng, _ = _make_rng(seed, pass_index, salt="cohort_assignment")
    profiles: list[dict[str, Any]] = []
    for i in range(n):
        c = Cohort.TAIL if cohort_rng.randint(1, 100) <= 30 else Cohort.COMMON
        profiles.append(_build_profile(seed, pass_index, c, i))
    return profiles
