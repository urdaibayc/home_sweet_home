"""Parse Cloudflare Logpush HTTP request payloads."""

from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .schema import ALL_FIELD_NAMES, CF_FIELDS, FIELD_BY_NAME

ARRAY_FIELDS = {field.name for field in CF_FIELDS if field.kind == "array_string"}
REQUIRED_FIELDS = {field.name for field in CF_FIELDS if field.required}
_INT_RE = re.compile(r"^-?\d+$")


@dataclass
class ParseResult:
    records: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    total: int = 0


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    if data[:2] == b"\x1f\x8b" or path.suffix.lower() == ".gz":
        data = gzip.decompress(data)
    return data.decode("utf-8", errors="replace")


def _iter_objects(text: str) -> list[Any]:
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        value = json.loads(text)
        return value if isinstance(value, list) else [value]
    try:
        value = json.loads(text)
        return [value] if isinstance(value, dict) else value
    except json.JSONDecodeError:
        objects = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            objects.append(json.loads(line))
        return objects


def _normalize_timestamp(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if abs(number) >= 1e17:
            number /= 1e9
        elif abs(number) >= 1e12:
            number /= 1e3
        return datetime.fromtimestamp(number, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if re.fullmatch(r"-?\d+(\.\d+)?", raw):
            return _normalize_timestamp(float(raw))
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    raise ValueError(f"Unsupported timestamp value: {value!r}")


def _normalize_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if not _INT_RE.match(raw):
            raise ValueError(f"Not an integer: {value!r}")
        return int(raw)
    raise ValueError(f"Not an integer: {value!r}")


def _normalize_array(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = [raw]
        if not isinstance(parsed, list):
            parsed = [parsed]
        return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
    raise ValueError(f"Not an array: {value!r}")


def _normalize_string(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def normalize_record(
    raw: dict[str, Any],
    ip_hash: Callable[[str], str] | None,
    strict: bool = False,
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, ["record is not a JSON object"]

    unknown = sorted(set(raw) - set(ALL_FIELD_NAMES))
    if unknown:
        message = f"unknown fields: {', '.join(unknown)}"
        if strict:
            return None, [message]
        errors.append(message)

    missing = sorted(name for name in REQUIRED_FIELDS if raw.get(name) in (None, ""))
    if missing:
        return None, [f"missing required fields: {', '.join(missing)}"]

    record: dict[str, Any] = {}
    for name in ALL_FIELD_NAMES:
        field = FIELD_BY_NAME[name]
        value = raw.get(name)
        try:
            if field.kind == "timestamp":
                normalized = _normalize_timestamp(value)
            elif field.kind == "int":
                normalized = _normalize_int(value)
            elif field.kind == "array_string":
                normalized = _normalize_array(value)
            else:
                normalized = _normalize_string(value)
        except (TypeError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
            if strict:
                return None, errors
            normalized = None
        # Never keep the raw IP in the normalized record used by local storage
        # or telemetry. The HMAC is added below.
        record[field.column] = None if field.name == "ClientIP" else normalized

    client_ip = raw.get("ClientIP")
    record["client_ip_hash"] = ip_hash(str(client_ip)) if client_ip and ip_hash else None
    return record, errors


def parse_text(
    text: str,
    *,
    ip_hash: Callable[[str], str] | None = None,
    strict: bool = False,
) -> ParseResult:
    result = ParseResult()
    try:
        objects = _iter_objects(text)
    except (json.JSONDecodeError, TypeError) as exc:
        result.errors.append(f"invalid JSON: {exc}")
        return result

    result.total = len(objects)
    for index, raw in enumerate(objects, start=1):
        record, errors = normalize_record(raw, ip_hash=ip_hash, strict=strict)
        result.errors.extend(f"record {index}: {message}" for message in errors)
        if record is not None:
            result.records.append(record)
    return result


def parse_file(
    path: Path,
    *,
    ip_hash: Callable[[str], str] | None = None,
    strict: bool = False,
) -> ParseResult:
    return parse_text(_read_text(path), ip_hash=ip_hash, strict=strict)


def make_ip_hasher(secret: str) -> Callable[[str], str]:
    def hasher(ip: str) -> str:
        return hmac.new(secret.encode("utf-8"), ip.encode("utf-8"), hashlib.sha256).hexdigest()

    return hasher
