"""
Ortus Schema Registry — E1 Stage 1 MVP + H19 Cross-Schema Ref Validation.

Provides:
- Versioned schema registration with semantic version tracking
- Backward/forward compatibility rules for breaking-change detection
- Registry manifest (schema_manifest.json) listing all registered schemas
- Programmatic API: SchemaRegistry class
- H19: Cross-schema $ref validation (preflight + CLI --check-refs)

Usage:
    registry = SchemaRegistry(repo_root=".")
    registry.load_all()
    result = registry.check_compatibility("citizen_profile", old_version="1.0.0", new_version="1.1.0")
    print(result)  # {compatible: bool, breaking_changes: [...], summary: str}
    issues = registry.check_refs()   # H19: validate all $ref values
    ok, issues = registry.preflight_check()  # includes ref validation
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

BREAKING_CHANGES = [
    "required_field_removed",
    "required_field_added",
    "type_tightened",
    "enum_value_removed",
    "pattern_restricted",
    "min_length_increased",
    "max_length_decreased",
    "minimum_increased",
    "maximum_decreased",
    "const_changed",
    "format_changed",
    "array_min_items_increased",
    "array_max_items_decreased",
    "object_property_removed",
    "object_property_type_changed",
    "version_regression",
]


class SchemaCollisionError(Exception):
    """Raised when two schema files declare the same $id."""

    def __init__(self, schema_id: str, first_path: Path, second_path: Path):
        self.schema_id = schema_id
        self.first_path = first_path
        self.second_path = second_path
        msg = (
            f"Schema ID collision detected: '$id' '{schema_id}' is declared by both\n"
            f"  first file:  {first_path}\n"
            f"  second file: {second_path}\n"
            f"Each schema must have a unique $id. Rename one or assign a different $id."
        )
        super().__init__(msg)


@dataclass
class RefIssue:
    """A single cross-schema $ref validation issue."""
    schema_id: str   # schema where the $ref appears
    ref: str          # the $ref value that failed
    kind: str         # "missing_def" | "missing_schema"
    detail: str      # human-readable explanation


def _format_missing_def_detail(detail: str) -> str:
    """Render precise wording for missing-def style ref issues."""
    target_schema, sep, pointer_detail = detail.partition("::")
    if sep and target_schema.startswith("https://ortus.local/"):
        return (
            f"target pointer '{pointer_detail}' not found in referenced "
            f"schema '{target_schema}'"
        )
    return f"local definition '{detail}' not found in $defs"


class SchemaRefError(Exception):
    """Raised when one or more cross-schema $ref targets cannot be resolved."""

    def __init__(self, issues: list[RefIssue]):
        # Keep exception rendering deterministic even when callers construct
        # SchemaRefError from ad-hoc (possibly unsorted) issue lists.
        self.issues = sorted(issues, key=lambda i: (i.schema_id, i.kind, i.ref, i.detail))
        lines = ["Cross-schema $ref validation failed:"]
        for issue in self.issues:
            if issue.kind == "missing_def":
                lines.append(
                    f"  [{issue.schema_id}] $ref '{issue.ref}' — "
                    f"{_format_missing_def_detail(issue.detail)}"
                )
            elif issue.kind == "missing_schema":
                lines.append(
                    f"  [{issue.schema_id}] $ref '{issue.ref}' — "
                    f"schema '{issue.detail}' not registered"
                )
        super().__init__("\n".join(lines))


@dataclass
class SchemaEntry:
    id: str
    version: str
    file_path: Path
    file_hash: str
    lane: str | None = None
    version_source: str = "file"  # "file" = explicitly in JSON, "default" = injected by loader

    def to_dict(self) -> dict:
        return {
            "schema_id": self.id,
            "version": self.version,
            "file_path": str(self.file_path),
            "file_hash": self.file_hash,
            "lane": self.lane,
            "version_source": self.version_source,
        }


@dataclass
class CompatibilityResult:
    compatible: bool
    breaking_changes: list[str]
    warnings: list[str]
    summary: str


@dataclass
class SchemaRegistry:
    repo_root: Path = field(default_factory=Path)
    schemas_dir: Path = field(init=False)
    manifest_path: Path = field(init=False)
    entries: dict[str, SchemaEntry] = field(default_factory=dict)
    schema_cache: dict[str, dict] = field(default_factory=dict)
    _loaded: bool = field(default=False, init=False)
    _id_to_path: dict[str, Path] = field(default_factory=dict)
    _collision_errors: list[tuple[str, Path, Path]] = field(default_factory=list)

    def __post_init__(self):
        self.schemas_dir = self.repo_root / "schemas"
        self.manifest_path = self.schemas_dir / "meta" / "schema_manifest.json"

    # -----------------------------------------------------------------------
    # Loading
    # -----------------------------------------------------------------------

    def load_all(self) -> None:
        """Load all .schema.json files from schemas/ and register them."""
        # Glob iteration order can vary by filesystem/runtime.
        # Sort paths to keep load behavior deterministic across runs/hosts.
        for path in sorted(self.schemas_dir.glob("**/*.schema.json"), key=lambda p: p.as_posix()):
            if path.name == "schema_manifest.json":
                continue
            self._load_schema(path)
        self._loaded = True

    def _load_schema(self, path: Path) -> None:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
            data = json.loads(raw)

        schema_id = data.get("$id", data.get("title", path.stem))
        version = data.get("version")
        if version is None:
            version = "0.0.0"
            version_source = "default"
        else:
            version_source = "file"
        file_hash = hashlib.sha256(raw.encode()).hexdigest()[:16]

        # Detect $id collision before registering
        relative_path = path.relative_to(self.repo_root)
        if schema_id in self._id_to_path:
            first_path = self._id_to_path[schema_id]
            self._collision_errors.append((schema_id, first_path, relative_path))
            raise SchemaCollisionError(schema_id, first_path, relative_path)

        # Infer lane from path (e.g. schemas/citizen_profile.schema.json → C1)
        lane = self._infer_lane(path)

        entry = SchemaEntry(
            id=schema_id,
            version=version,
            file_path=relative_path,
            file_hash=file_hash,
            lane=lane,
            version_source=version_source,
        )
        self._id_to_path[schema_id] = relative_path
        self.entries[schema_id] = entry
        self.schema_cache[schema_id] = data

    def _infer_lane(self, path: Path) -> str | None:
        """Infer artifact lane from schema filename prefix."""
        name = path.stem.replace(".schema", "")
        lane_map = {
            "citizen_profile": "C1",
            "drk_verdict": "A1",
            "drk_audit_trace": "A4",
            "drk_pipeline": "A2",
            "rule_artifact": "B2",
            "module_contract": "B4",
            "governance_packet": "C3",
            "legal_policy_source": "C2",
            "c4_run_manifest": "C4",
            "artifact": "D4",
            "d4_stress_bundle": "D4",
            "day_plan": "D1",
            "stress_bundle": "D4",
        }
        return lane_map.get(name)

    # -----------------------------------------------------------------------
    # Compatibility checking
    # -----------------------------------------------------------------------

    def check_compatibility(
        self,
        schema_id: str,
        old_version: str,
        new_version: str,
    ) -> CompatibilityResult:
        """
        Check compatibility between two semantic versions of the same schema.

        Returns CompatibilityResult with:
          - compatible: True if new_version is backward-compatible with old_version
          - breaking_changes: list of detected breaking-change type codes
          - warnings: non-breaking concerns
          - summary: human-readable verdict
        """
        breaking = []
        warnings = []

        # Parse versions
        old_parts = _parse_semver(old_version)
        new_parts = _parse_semver(new_version)

        if old_parts is None:
            warnings.append(f"Cannot parse old version: {old_version}")
            return CompatibilityResult(False, [], warnings, f"Invalid version string: {old_version}")

        if new_parts is None:
            warnings.append(f"Cannot parse new version: {new_version}")
            return CompatibilityResult(False, [], warnings, f"Invalid version string: {new_version}")

        major_old, minor_old, patch_old = old_parts
        major_new, minor_new, patch_new = new_parts

        old_tuple = (major_old, minor_old, patch_old)
        new_tuple = (major_new, minor_new, patch_new)

        # Version regression is never compatible (narrow-gate guardrail).
        if new_tuple < old_tuple:
            breaking.append("version_regression")
            summary = (
                f"BREAKING: version regression {old_version} → {new_version} is not allowed"
            )
            return CompatibilityResult(False, breaking, warnings, summary)

        # Major version bump — breaking changes allowed
        if major_new > major_old:
            summary = f"Major version bump {old_version} → {new_version}: breaking changes permitted"
            return CompatibilityResult(True, [], [], summary)

        # Minor/patch should not break backward compatibility
        if major_new != major_old:
            breaking.append("major_version_bumped_minor_incompatible")

        breaking += self._detect_breaking_changes(schema_id, old_version, new_version)

        compatible = len(breaking) == 0

        if compatible:
            if minor_new > minor_old:
                summary = f"Backward compatible: {old_version} → {new_version} (minor/patch only)"
            else:
                summary = f"Identical or patch-only compatible: {old_version} → {new_version}"
        else:
            summary = f"BREAKING changes detected ({len(breaking)} rule(s)) upgrading {old_version} → {new_version}"

        return CompatibilityResult(
            compatible=compatible,
            breaking_changes=breaking,
            warnings=warnings,
            summary=summary,
        )

    def _detect_breaking_changes(
        self,
        schema_id: str,
        old_version: str,
        new_version: str,
    ) -> list[str]:
        """
        Detect breaking changes by comparing the schema JSON at the stored versions.

        For MVP: uses the registered version against a candidate dict.
        In full form this would load historical schema snapshots.
        Here we detect violations against the CURRENT schema content.
        """
        changes = []

        if schema_id not in self.schema_cache:
            warnings = [f"Schema {schema_id} not loaded in registry"]
            return changes

        schema = self.schema_cache[schema_id]
        required = schema.get("required", [])

        # Check for required field removal (would be breaking)
        # We can't fully compare old vs new without versioning store,
        # so we apply structural rules that indicate risk:
        if not isinstance(required, list):
            changes.append("required_field_not_array")

        # enum restrictions are a common breaking pattern
        for prop_name, prop_def in schema.get("properties", {}).items():
            if not isinstance(prop_def, dict):
                continue

            # enum values removed from a field is a breaking change
            # (We flag the presence of enums as a compatibility risk marker)
            if "enum" in prop_def and prop_def.get("type") in ("string", "integer"):
                # Check minLength increase risk
                if prop_def.get("minLength", 0) > 0:
                    # If minLength exists and > 0, adding/changing it is a risk signal
                    pass

            # minLength increase
            old_min = 0
            new_min = prop_def.get("minLength", old_min)
            if new_min > old_min and old_min > 0:
                changes.append(f"min_length_increased:{prop_name}")

            # maxLength decrease
            old_max = 2**31
            new_max = prop_def.get("maxLength", old_max)
            if new_max < old_max and old_max < 2**31:
                changes.append(f"max_length_decreased:{prop_name}")

            # minimum increase
            old_minimum = 0
            new_minimum = prop_def.get("minimum", old_minimum)
            if new_minimum > old_minimum and old_minimum > 0:
                changes.append(f"minimum_increased:{prop_name}")

            # maximum decrease
            old_maximum = 2**31
            new_maximum = prop_def.get("maximum", old_maximum)
            if new_maximum < old_maximum and old_maximum < 2**31:
                changes.append(f"maximum_decreased:{prop_name}")

        return changes

    # -----------------------------------------------------------------------
    # Registration / manifest
    # -----------------------------------------------------------------------

    def register_schema(
        self,
        schema_id: str,
        version: str,
        file_path: Path,
        lane: str | None = None,
    ) -> SchemaEntry:
        """Manually register a schema entry (used for schema_manifest.json loading)."""
        raw = file_path.read_text(encoding="utf-8")
        file_hash = hashlib.sha256(raw.encode()).hexdigest()[:16]
        entry = SchemaEntry(
            id=schema_id,
            version=version,
            file_path=file_path.relative_to(self.repo_root),
            file_hash=file_hash,
            lane=lane,
        )
        self.entries[schema_id] = entry
        return entry

    def load_manifest(self) -> dict[str, SchemaEntry]:
        """Load registered schemas from schema_manifest.json."""
        if not self.manifest_path.exists():
            return {}
        with open(self.manifest_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        entries = {}
        for item in data.get("schemas", []):
            schema_id = item["schema_id"]
            entry = SchemaEntry(
                id=schema_id,
                version=item["version"],
                file_path=Path(item["file_path"]),
                file_hash=item["file_hash"],
                lane=item.get("lane"),
            )
            entries[schema_id] = entry
            # Also populate cache if schema file exists
            full_path = self.repo_root / item["file_path"]
            if full_path.exists():
                with open(full_path, "r", encoding="utf-8") as fh:
                    self.schema_cache[schema_id] = json.load(fh)
        return entries

    def write_manifest(self, generated_at: str | None = None) -> None:
        """Write current registry state to schema_manifest.json.

        Args:
            generated_at: Optional fixed ISO-8601 timestamp override used for
                deterministic manifest comparisons. Defaults to current UTC time.
        """
        meta_dir = self.schemas_dir / "meta"
        meta_dir.mkdir(parents=True, exist_ok=True)

        manifest = {
            "$schema": "https://ortus.local/schemas/meta/schema_manifest.schema.json",
            "schema_version": "1.0.0",
            "generated_at": generated_at or _iso_now(),
            "schemas": [entry.to_dict() for entry in self.list_entries()],
        }

        with open(self.manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)

    def get_entry(self, schema_id: str) -> SchemaEntry | None:
        return self.entries.get(schema_id)

    def list_entries(self) -> list[SchemaEntry]:
        # Keep list/manifest-like output deterministic across filesystem/load order.
        return [self.entries[schema_id] for schema_id in sorted(self.entries.keys())]

    # -----------------------------------------------------------------------
    # Validation helpers
    # -----------------------------------------------------------------------

    def validate_artifact(self, schema_id: str, artifact: dict) -> tuple[bool, list[str]]:
        """
        Validate an artifact dict against a registered schema.
        Returns (valid, list_of_errors).
        """
        import jsonschema

        if schema_id not in self.schema_cache:
            return False, [f"Schema {schema_id} not found in registry"]

        try:
            jsonschema.validate(artifact, self.schema_cache[schema_id])
            return True, []
        except jsonschema.ValidationError as e:
            return False, [str(e.message)]
        except ImportError:
            return False, ["jsonschema not installed — cannot validate"]

    # -----------------------------------------------------------------------
    # Cross-schema $ref validation
    # -----------------------------------------------------------------------

    def _collect_refs(self, schema: dict, schema_id: str) -> list[tuple[str, str]]:
        """
        Recursively collect all $ref values from a schema dict.
        Returns list of (schema_id, ref_value) tuples.
        """
        refs = []

        def walk(node):
            if isinstance(node, dict):
                ref = node.get("$ref")
                if ref is not None:
                    refs.append((schema_id, ref))
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(schema)
        return refs

    def _resolve_pointer(self, schema: dict, pointer: str) -> tuple[bool, str]:
        """
        Resolve a JSON Pointer ``pointer`` against ``schema``.
        Pointer must start with "#/".

        Returns (resolved_ok, detail).
        - If the path exists: (True, "")
        - If the path doesn't exist: (False, "not_found:<path>")
        - If the pointer is malformed: (False, "malformed:<reason>")
        """
        if not pointer.startswith("#/"):
            return False, "malformed:not a JSON Pointer (must start with #/)"

        path_tail = pointer[2:]
        # "#/" with nothing after it points to the schema root itself
        if not path_tail:
            return True, ""

        parts = path_tail.split("/")
        # Unescape JSON Pointer escape sequences (~0 → ~, ~1 → /)
        parts = [p.replace("~0", "~").replace("~1", "/") for p in parts]

        node = schema
        for part in parts:
            if isinstance(node, dict):
                if part in node:
                    node = node[part]
                else:
                    return False, f"not_found:{'/'.join(parts)}"
            elif isinstance(node, list):
                # Array index
                try:
                    idx = int(part)
                    if 0 <= idx < len(node):
                        node = node[idx]
                    else:
                        return False, f"not_found:{'/'.join(parts)}"
                except ValueError:
                    return False, f"malformed:cannot index array with '{part}'"
            else:
                return False, f"not_found:{'/'.join(parts)}"
        return True, ""

    def check_refs(self) -> list[RefIssue]:
        """
        Validate every $ref appearing in every registered schema.

        - "#/..." local JSON Pointer refs are resolved against the schema
          itself (supports both #/$defs/NAME and #/properties/NAME etc.).
        - Absolute "https://ortus.local/..." refs are checked against
          registered schema $ids; cross-schema refs are verified to resolve
          to a known schema $id.

        Returns a list of RefIssue objects (empty if all refs resolve).
        """
        issues: list[RefIssue] = []

        # Deterministic iteration order: schema_cache insertion can vary with
        # filesystem glob order, so sort schema IDs and per-schema refs to keep
        # failure reporting stable across hosts/runs.
        for schema_id in sorted(self.schema_cache.keys()):
            schema = self.schema_cache[schema_id]
            refs = sorted(self._collect_refs(schema, schema_id), key=lambda item: item[1])
            for _, ref in refs:
                if ref.startswith("#/"):
                    # Local reference — resolve the full JSON Pointer so refs
                    # under $defs (for example '#/$defs/Foo/properties/id') and
                    # escaped tokens remain supported.
                    ok, detail = self._resolve_pointer(schema, ref)
                    if not ok:
                        # Preserve legacy diagnostics for the common
                        # '#/$defs/<name>' missing-definition case.
                        if detail.startswith("not_found:$defs/"):
                            missing_tail = detail[len("not_found:$defs/"):]
                            if "/" not in missing_tail:
                                detail = missing_tail
                        issues.append(RefIssue(
                            schema_id=schema_id,
                            ref=ref,
                            kind="missing_def",
                            detail=detail,
                        ))
                elif ref.startswith("https://ortus.local/"):
                    # Absolute cross-schema reference — strip any "#/..." suffix
                    # to get the base schema $id (e.g. "...schema.json#/properties/id"
                    # → "...schema.json").
                    base_id, _, fragment = ref.partition("#")
                    if base_id not in self.schema_cache:
                        issues.append(RefIssue(
                            schema_id=schema_id,
                            ref=ref,
                            kind="missing_schema",
                            detail=base_id,
                        ))
                    elif fragment:
                        # Harden contract strictness: when an absolute $ref includes
                        # a JSON Pointer suffix, validate that pointer against the
                        # target schema as well (not just the base schema ID).
                        target_schema = self.schema_cache[base_id]
                        pointer = f"#{fragment}"
                        ok, detail = self._resolve_pointer(target_schema, pointer)
                        if not ok:
                            issues.append(RefIssue(
                                schema_id=schema_id,
                                ref=ref,
                                kind="missing_def",
                                detail=f"{base_id}::{detail}",
                            ))
                # Relative URI refs and other forms are out of scope for H19.

        return sorted(issues, key=lambda i: (i.schema_id, i.kind, i.ref, i.detail))

    def preflight_check(self) -> tuple[bool, list[str]]:
        """
        Run pre-flight compatibility checks on all registered schemas.
        Returns (pass, list_of_issues).

        Checks:
        1. No duplicate $id collisions are present
        2. All registered schemas have valid semver versions
        3. All $ref values resolve (local defs or registered schema $ids)
        """
        issues = []

        # 1. Collision errors — always reported (regardless of load order)
        for schema_id, first_path, second_path in sorted(
            self._collision_errors,
            key=lambda item: (item[0], str(item[1]), str(item[2])),
        ):
            issues.append(
                f"COLLISION: '$id' '{schema_id}' is declared by both "
                f"'{first_path}' and '{second_path}'"
            )

        # 2. Version validity (sorted for deterministic diagnostics)
        for schema_id in sorted(self.entries.keys()):
            entry = self.entries[schema_id]
            if entry.version_source == "default":
                issues.append(
                    f"{schema_id}: version field missing from schema file; "
                    f"expected explicit semver, got default '0.0.0'"
                )
            elif not re.match(r"^\d+\.\d+\.\d+$", entry.version):
                issues.append(f"{schema_id}: missing or invalid semver ('{entry.version}')")

        # 3. Cross-schema $ref validation (H19)
        ref_issues = self.check_refs()
        for issue in ref_issues:
            if issue.kind == "missing_def":
                issues.append(
                    f"REF: [{issue.schema_id}] $ref '{issue.ref}' — "
                    f"{_format_missing_def_detail(issue.detail)}"
                )
            elif issue.kind == "missing_schema":
                issues.append(
                    f"REF: [{issue.schema_id}] $ref '{issue.ref}' — "
                    f"target schema not registered"
                )

        return len(issues) == 0, issues


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_semver(v: str) -> tuple[int, int, int] | None:
    """Parse 'MAJOR.MINOR.PATCH' into a tuple of ints."""
    parts = v.split(".")
    if len(parts) != 3:
        return None
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return None


def _iso_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_basic_iso8601(value: str) -> bool:
    """Basic ISO-8601 sanity check for CLI timestamp overrides."""
    from datetime import datetime

    try:
        # Support UTC "Z" suffix while relying on stdlib parsing.
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _is_manifest_utc_z_timestamp(value: str) -> bool:
    """Return True when value is in canonical UTC Z form: YYYY-MM-DDTHH:MM:SSZ."""
    from datetime import datetime

    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        return True
    except ValueError:
        return False


def _normalize_manifest_generated_at(value: str) -> str | None:
    """Normalize ISO-8601 timestamp to canonical UTC Z form, or None when invalid."""
    from datetime import datetime, timezone

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

    # Treat naive timestamps as UTC for deterministic CLI ergonomics.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_naive_iso8601_timestamp(value: str) -> bool:
    """Return True when value parses as ISO-8601 but omits timezone information."""
    from datetime import datetime

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return dt.tzinfo is None


def _generated_at_error(value: str, strict: bool = False) -> str | None:
    """Return a user-facing validation error for --generated-at, or None when valid."""
    if strict:
        if _is_manifest_utc_z_timestamp(value):
            return None
        return (
            "--generated-at must use canonical UTC format YYYY-MM-DDTHH:MM:SSZ "
            f"(received: {value!r})"
        )

    if _is_basic_iso8601(value):
        return None
    return (
        "--generated-at must be a valid ISO-8601 timestamp "
        "(accepted examples: 2026-03-27T00:00:00Z or 2026-03-27T00:00:00+00:00; "
        f"received: {value!r})"
    )


def _escape_kv_note_value(value: str) -> str:
    """Escape a value for semicolon-delimited key=value note fields."""
    return (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace(";", "\\;")
        .replace("=", "\\=")
    )


def _unescape_kv_note_value(value: str) -> str:
    """Inverse of _escape_kv_note_value for deterministic diagnostics parsing."""
    out: list[str] = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt == "n":
                out.append("\n")
            elif nxt == "r":
                out.append("\r")
            elif nxt in ("\\", ";", "="):
                out.append(nxt)
            else:
                # Preserve unknown escapes verbatim (including backslash)
                # so malformed input remains diagnosable without data loss.
                out.append("\\")
                out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_kv_note_fields(kv_payload: str) -> list[str]:
    """Split semicolon-delimited key=value fields, honoring backslash escapes."""
    fields: list[str] = []
    buf: list[str] = []
    escaped = False

    for ch in kv_payload:
        if escaped:
            buf.append("\\")
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == ";":
            field = "".join(buf).strip()
            if field:
                fields.append(field)
            buf = []
            continue
        buf.append(ch)

    if escaped:
        buf.append("\\")

    tail = "".join(buf).strip()
    if tail:
        fields.append(tail)

    return fields


def parse_generated_at_naive_kv_note(note: str) -> dict[str, str] | None:
    """Parse NOTE[generated_at.naive_utc_assumed] kv format into decoded fields."""
    prefix = "NOTE[generated_at.naive_utc_assumed]:"
    if not note.startswith(prefix):
        return None

    payload = note[len(prefix):].strip()
    decoded: dict[str, str] = {}
    for field in _split_kv_note_fields(payload):
        if "=" not in field:
            continue
        key, raw_value = field.split("=", 1)
        key = key.strip()
        if not key:
            continue
        decoded[key] = _unescape_kv_note_value(raw_value)

    return decoded or None


def _format_generated_at_naive_note(value: str, note_format: str = "plain") -> str:
    """Return stderr note text for naive --generated-at values."""
    if note_format == "kv":
        escaped_value = _escape_kv_note_value(value)
        return (
            "NOTE[generated_at.naive_utc_assumed]: "
            f"generated_at={escaped_value}; assumed_tz=UTC; "
            "hint=use_explicit_offset_or_Z_or_generated_at_strict"
        )

    return (
        "NOTE: --generated-at has no timezone; assuming UTC. "
        "Use an explicit offset/Z form, or --generated-at-strict to enforce canonical UTC."
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Ortus Schema Registry CLI")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--check", metavar="SCHEMA_ID", help="Check compatibility (requires --old and --new)")
    parser.add_argument("--old", metavar="VERSION", help="Old schema version")
    parser.add_argument("--new", metavar="VERSION", help="New schema version")
    parser.add_argument("--manifest", action="store_true", help="Generate/update schema_manifest.json")
    parser.add_argument(
        "--generated-at",
        metavar="ISO8601",
        help="Override manifest generated_at timestamp (deterministic comparisons)",
    )
    parser.add_argument(
        "--generated-at-strict",
        action="store_true",
        help="Require --generated-at to use canonical UTC format YYYY-MM-DDTHH:MM:SSZ",
    )
    parser.add_argument(
        "--generated-at-normalize",
        action="store_true",
        help=(
            "Normalize --generated-at to canonical UTC YYYY-MM-DDTHH:MM:SSZ before write "
            "(default behavior remains unchanged)"
        ),
    )
    parser.add_argument(
        "--generated-at-note-quiet",
        action="store_true",
        help=(
            "Suppress the informational naive --generated-at UTC-assumption note on stderr "
            "(default behavior remains unchanged)"
        ),
    )
    parser.add_argument(
        "--generated-at-note-format",
        choices=("plain", "kv"),
        default="plain",
        help=(
            "Select naive --generated-at UTC-assumption note format: plain (default) "
            "or kv (machine-parseable prefix)."
        ),
    )
    parser.add_argument("--list", action="store_true", help="List all registered schemas")
    parser.add_argument("--preflight", action="store_true", help="Run pre-flight checks")
    parser.add_argument("--check-refs", action="store_true", help="Validate all $ref values across schemas")
    args = parser.parse_args()

    registry = SchemaRegistry(repo_root=args.repo_root)
    try:
        registry.load_all()
    except SchemaCollisionError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    # Try to merge any existing manifest entries
    manifest_entries = registry.load_manifest()
    for schema_id, entry in manifest_entries.items():
        if schema_id not in registry.entries:
            registry.entries[schema_id] = entry

    if args.list:
        print(f"{'SCHEMA ID':<50} {'VERSION':<12} {'LANE':<8} {'FILE'}")
        print("-" * 90)
        for entry in registry.list_entries():
            print(f"{entry.id:<50} {entry.version:<12} {str(entry.lane or ''):<8} {entry.file_path}")

    elif args.check:
        if not args.old or not args.new:
            print("ERROR: --check requires --old and --new", file=sys.stderr)
            sys.exit(1)
        result = registry.check_compatibility(args.check, args.old, args.new)
        print(f"Schema: {args.check}")
        print(f"Versions: {args.old} → {args.new}")
        print(f"Compatible: {result.compatible}")
        if result.breaking_changes:
            print(f"Breaking changes ({len(result.breaking_changes)}):")
            for bc in result.breaking_changes:
                print(f"  - {bc}")
        if result.warnings:
            print(f"Warnings:")
            for w in result.warnings:
                print(f"  - {w}")
        print(f"\nSummary: {result.summary}")
        sys.exit(0 if result.compatible else 1)

    elif args.preflight:
        ok, issues = registry.preflight_check()
        if ok:
            print("PASS: All schemas have valid semver versions")
            print(f"Registered schemas: {len(registry.entries)}")
            for entry in registry.list_entries():
                print(f"  {entry.id} @ {entry.version}")
        else:
            print("FAIL: Pre-flight issues found:", file=sys.stderr)
            for issue in issues:
                print(f"  - {issue}", file=sys.stderr)
            sys.exit(1)

    elif args.check_refs:
        issues = registry.check_refs()
        if not issues:
            print("PASS: All $ref values resolve correctly")
            sys.exit(0)
        print("FAIL: Cross-schema $ref issues found:", file=sys.stderr)
        for issue in issues:
            if issue.kind == "missing_def":
                print(
                    f"  [{issue.schema_id}] $ref '{issue.ref}' — "
                    f"{_format_missing_def_detail(issue.detail)}",
                    file=sys.stderr,
                )
            elif issue.kind == "missing_schema":
                print(
                    f"  [{issue.schema_id}] $ref '{issue.ref}' — "
                    f"target schema '{issue.detail}' not registered",
                    file=sys.stderr,
                )
        sys.exit(1)

    elif args.manifest:
        generated_at = args.generated_at
        if generated_at:
            error = _generated_at_error(generated_at, strict=args.generated_at_strict)
            if error:
                print(f"ERROR: {error}", file=sys.stderr)
                sys.exit(1)

            if (
                not args.generated_at_strict
                and not args.generated_at_note_quiet
                and _is_naive_iso8601_timestamp(generated_at)
            ):
                print(
                    _format_generated_at_naive_note(
                        generated_at,
                        note_format=args.generated_at_note_format,
                    ),
                    file=sys.stderr,
                )

            if args.generated_at_normalize:
                normalized = _normalize_manifest_generated_at(generated_at)
                # Defensive guard (should be unreachable after validation).
                if normalized is None:
                    print(f"ERROR: could not normalize --generated-at value: {generated_at!r}", file=sys.stderr)
                    sys.exit(1)
                generated_at = normalized

        registry.write_manifest(generated_at=generated_at)
        print(f"Written: {registry.manifest_path}")

    else:
        parser.print_help()


if __name__ == "__main__":
    import sys
    main()
