from __future__ import annotations

import re


class ValidationError(ValueError):
    pass


PATTERNS = {
    "project": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
    "bucket": r"[a-z0-9][a-z0-9_.-]{1,61}[a-z0-9]",
    "pubsub_id": r"[A-Za-z][A-Za-z0-9._~+%-]{2,254}",
    "service_account": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
    "secret": r"[A-Za-z0-9_-]{1,255}",
    "firestore_db": r"\(default\)|[a-z][a-z0-9-]{2,61}[a-z0-9]",
    "resource": r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?",
    "bq_id": r"[A-Za-z0-9_]{1,1024}",
    "location": r"[a-z0-9][a-z0-9-]{0,39}",
    "role": r"roles/[A-Za-z0-9_.]+|projects/[a-z0-9-]+/roles/[A-Za-z0-9_.]+",
    "member": r"(user|serviceAccount|group|domain):[A-Za-z0-9@._-]+",
    "label": r"[a-z0-9_-]{0,63}",
}


def check(kind: str, value: str) -> str:
    if kind not in PATTERNS:
        raise ValidationError(f"unknown name kind: {kind}")
    if not isinstance(value, str) or not re.fullmatch(PATTERNS[kind], value):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if kind in ("bucket", "pubsub_id") and value.lower().startswith("goog"):
        raise ValidationError(f"{kind} names cannot start with 'goog': {value!r}")
    return value
