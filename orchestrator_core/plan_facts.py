"""What a step really does, in plain words. The chat and the website both show this.

Every parameter is shown unless it is the step's own name, a place, or on the
HARMLESS list. A new action or parameter is therefore shown without any change here.
"""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any, Iterable, Mapping

from orchestrator_core import naming, secrecy
from orchestrator_core.registry import get, secret_fields

PLACES = frozenset({"location", "region", "location_id", "cloud_run_region", "dest_location"})
HARMLESS = frozenset({"description", "use_partitioned_tables"})
# The step's own name can also be under these keys. It is in the plan's Name column.
_OWN_NAME = frozenset({"display_name", "pipeline", "endpoint"})
# Their values can hold passwords, so only the setting names are shown.
_SETTINGS = frozenset({"env"})
_MAX_VALUE = 300

_LABELS = {
    "allow": "Open ports", "auto_ack": "Removes messages once read", "env": "Settings your app reads",
    "host": "Can sign in from", "machine_type": "Machine size", "range": "Addresses",
    "source_ranges": "Allowed addresses", "threshold_value": "Alert above",
}
_PRIVATE = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "fc00::/7", "fe80::/10")
]
_EVERYONE = {"allusers", "allauthenticatedusers"}
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def facts(action: str, params: Mapping[str, Any] | None, shown: str = "") -> list[str]:
    """One plain sentence for each thing this step does. `shown` is the name already on screen."""
    return [text for text, _risky in _sentences(action, params, shown)]


def risks(action: str, params: Mapping[str, Any] | None) -> list[str]:
    """The sentences that need their own approval: project roles, access for many, auto-delete, open addresses."""
    return [text for text, risky in _sentences(action, params, "") if risky]


def _real_params(action: str, params: Mapping[str, Any] | None) -> dict[str, Any]:
    """The values the worker will use, with the defaults the plan did not mention."""
    given = dict(params or {})
    registered = get(action)
    if registered is None:
        return given
    missing = [name for name in secret_fields(action) if name not in given]
    try:
        real = registered.params.model_validate({**given, **dict.fromkeys(missing, "not typed yet")}).model_dump(by_alias=True)
        return {key: value for key, value in real.items() if key not in missing}
    except ValueError:
        return given


_SECRET_LABELS = {
    "value": "Password or secret",
    "root_password": "Main password, at least 8 characters",
    "password": "Password, at least 8 characters",
}


def secret_label(field: str) -> str:
    """The name of a password box."""
    return _SECRET_LABELS.get(field) or _label(field)


def _sentences(action: str, params: Any, shown: str) -> list[tuple[str, bool]]:
    left = _real_params(action, params)
    out: list[tuple[str, bool]] = [
        ("You type its password in a box when you say yes, never in the chat.", False)
        for _name in secret_fields(action)
    ]

    if action == "storage.set_public_read":
        out.append(("Anyone on the internet can open every file in it.", True))
    if action == "compute.create_vm" and not left.get("public"):
        out.append(("It has no public address, so it can't download packages from the internet without extra setup (Cloud NAT).", False))
    if action == "cloud_sql.create_user" and left.get("host") == "%":
        left.pop("host")
        out.append(("This user can sign in from any address that can reach the server.", False))
    if action == "cloud_sql.create_instance":
        # Fixed in the action, so it is not a parameter.
        out.append(("Machine size: `db-f1-micro`, the smallest.", False))

    if action == "cloud_run.deploy_service" and (registered := get(action)) and left.get("image") == registered.params.model_fields["image"].default:
        left.pop("image")
        out.append(("It shows Google's sample page, not your site.", False))

    if "public" in left:
        if left.pop("public"):
            out.append(("Anyone on the internet can open this.", True))
        else:
            out.append(("Only people you allow can open it.", False))

    if left.get("replaces"):
        old, new = _clean(str(left.pop("replaces"))), _clean(str(left.pop("image", "")))
        out.append((f"Replaces the image that runs there now, `{old}`, with `{new}`.", True))

    if left.get("member") and left.get("role"):
        out.append(_grant(action, left))

    days = left.pop("expire_after_days", None)
    if days:
        many = days != 1
        out.append((f"Deletes every file {days} day{'s' if many else ''} after it was added, on its own.", True))
    versions = left.pop("num_newer_versions", None)
    if versions:
        out.append((f"Deletes an old version of a file on its own once there are {versions} newer.", True))
    if action == "firestore.set_ttl":
        out.append(_ttl(left))

    if left.get("source_ranges") and left.get("allow"):
        ranges, ports = _as_list(left.pop("source_ranges")), _as_list(left.pop("allow"))
        is_open = any(map(_is_open_range, ranges))
        out.append((f"Lets {_addresses(ranges)} reach these ports: {_ticks(ports)}.", is_open))
        if str(left.get("direction")).upper() == "INGRESS":
            left.pop("direction")  # "Reach" already says it.
    more = {"COMPARISON_GT": "above", "COMPARISON_LT": "below"}.get(str(left.get("comparison")))
    if more and "threshold_value" in left and "duration_seconds" in left:
        left.pop("comparison")
        number, seconds = left.pop("threshold_value"), left.pop("duration_seconds")
        out.append((f"Starts when the number is {more} {number:g} for {seconds} seconds.", False))
    if action == "cloud_sql.set_authorized_network" and left.get("network"):
        ranges = _as_list(left.pop("network"))
        out.append((f"Lets {_addresses(ranges)} reach the database server.",
                    any(map(_is_open_range, ranges))))
        out.append(("The server needs a public address for this. Turn it on first, on its Connections page in the Google Cloud console.", False))
    if left.pop("recursive", False):
        out.append(("Also deletes everything inside it.", False))

    for key, value in left.items():
        if key in PLACES or key in HARMLESS or value in (None, "", [], {}):
            continue
        own_name = naming.is_name_param(action, key) or key in _OWN_NAME
        if own_name and str(value) == shown:
            continue
        texts = [str(v) for v in value if isinstance(v, str)] if isinstance(value, list) else [str(value)]
        risky = any(_is_open_range(t) or t.lower() in _EVERYONE for t in texts)
        out.append((f"{_label(key)}: {_value(key, value)}.", risky))
    return out


def _grant(action: str, left: dict[str, Any]) -> tuple[str, bool]:
    member, role = str(left.pop("member")), str(left.pop("role"))
    who = _who(member)
    kind, resource = str(left.pop("resource_type", "") or ""), str(left.pop("resource", "") or "")
    whole = not resource
    where = (
        "your whole project"
        if whole
        else f"the {_clean(kind)} `{_clean(resource)}`"
    )
    text = f"Gives {who} the role `{_clean(role)}` on {where}."
    if role == "roles/owner":
        text += " That role can do anything, even remove you."
    elif role == "roles/editor":
        text += " That role can change or delete almost everything."
    return text, whole or _is_many(member)


_PERMISSIONS = {
    "roles/viewer": "see everything in",
    "roles/editor": "change or delete almost everything in",
    "roles/owner": "do anything, even remove you, in",
    "roles/storage.objectviewer": "see and download the files in",
    "roles/storage.objectcreator": "add files to",
    "roles/storage.objectuser": "see, add, change and delete the files in",
    "roles/storage.objectadmin": "see, add, change and delete the files in",
    "roles/pubsub.publisher": "send messages to",
    "roles/pubsub.subscriber": "read the messages from",
    "roles/secretmanager.secretaccessor": "read the password or key in",
    "roles/datastore.viewer": "see the records in",
    "roles/datastore.user": "see, add, change and delete the records in",
}


def people_to_name(steps: Iterable[Any], project: str) -> dict[str, str]:
    """Who the user must name before each step gives them access, by step id.

    Everyone counts, except the app account that the same plan makes.
    """
    steps = list(steps)
    own = {
        f"serviceaccount:{step.params.get('account_id')}@{project}.iam.gserviceaccount.com".lower()
        for step in steps if step.action == "iam.create_sa" and project
    }
    people = {}
    for step in steps:
        member = str(step.params.get("member") or "").strip().lower()
        if member and member not in own:
            people[step.id] = member.partition(":")[2].strip() or member
    return people


def _can(role: str, kind: str, resource: str) -> str:
    """What a role lets someone do, and where."""
    resource = _clean(resource)
    can = _PERMISSIONS.get(role.lower()) or f"use the role `{_clean(role)}` on"
    return f"{can} " + (f"the {_clean(kind)} `{resource}`" if resource else "your whole project")


def grant_text(step: Any) -> str:
    """What the tick box for this grant says."""
    member, role = str(step.params.get("member") or ""), str(step.params.get("role") or "")
    can = _can(role, str(step.params.get("resource_type") or ""), str(step.params.get("resource") or ""))
    who = _who(member)
    return f"Give {who} permission to {can}"


def granted_text(member: str, role: str, kind: str, resource: str) -> str:
    """What someone can do now, after a grant."""
    return f"{_who(member)} can {_can(role, kind, resource)}"


def _parts(member: str) -> list[str]:
    return [part.strip() for part in member.lower().split(":")]


def _is_many(member: str) -> bool:
    """Everyone, a whole domain or a group, however it was written."""
    return bool(_EVERYONE & set(_parts(member))) or _parts(member)[0] in {"group", "domain"}


def _who(member: str) -> str:
    if "allusers" in _parts(member):
        return "anyone on the internet"
    if "allauthenticatedusers" in _parts(member):
        return "anyone with a Google account"
    kind, _, address = member.partition(":")
    address = f"`{_clean(address or member)}`"
    return {
        "group": f"everyone in the group {address}",
        "domain": f"everyone with an address at {address}",
        "serviceAccount": f"the app account {address}",
    }.get(kind, address)


def _ttl(left: dict[str, Any]) -> tuple[str, bool]:
    field, offset = _clean(left.pop("field", "")), str(left.pop("expiration_offset", "") or "")
    match = re.fullmatch(r"(\d+)([smhd])", offset)
    if not offset:
        after = f"when the time in `{field}` has passed"
    else:
        seconds = int(match.group(1)) * _UNITS[match.group(2)] if match else 0
        days = seconds // 86400 if seconds and seconds % 86400 == 0 else 0
        wait = f"{days} day{'s' if days != 1 else ''}" if days else f"`{_clean(offset)}`"
        after = f"{wait} after the time in `{field}`"
    return f"Deletes records on its own {after}.", True


def _is_open_range(value: str) -> bool:
    """True for a range of internet addresses. One single address is not a range."""
    if "/" not in value:
        return False
    try:
        net = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        return False
    if net.num_addresses == 1:
        return False
    return not any(net.version == p.version and net.subnet_of(p) for p in _PRIVATE)


def _addresses(ranges: list[str]) -> str:
    text = _ticks(ranges)
    if any(r.strip().endswith("/0") for r in ranges):
        return f"anyone on the internet ({text})"
    if any(map(_is_open_range, ranges)):
        return f"a range of internet addresses ({text})"
    return f"only {text}"


def _as_list(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


def _ticks(values: list[str]) -> str:
    return ", ".join(f"`{_clean(v)}`" for v in values)


def _clean(value: Any) -> str:
    """Safe inside a code span: one line and no backticks."""
    return " ".join(str(value).replace("`", "'").split())


def _label(key: str) -> str:
    plain = key.strip("_").replace("_", " ")
    known = _LABELS.get(key)
    return known or plain[:1].upper() + plain[1:]


def _value(key: str, value: Any) -> str:
    hidden = "not shown here"
    if secrecy.is_secret_name(key) or hasattr(value, "get_secret_value"):
        return hidden
    if key in _SETTINGS and isinstance(value, dict):
        return f"{_ticks(list(value))} (values {hidden})"
    if isinstance(value, bool):
        return "yes" if value else "no"
    value = secrecy.show(value)
    if value is None:
        return hidden
    if isinstance(value, (list, tuple)) and all(isinstance(v, (str, int, float)) for v in value):
        return _ticks([str(v) for v in value])
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    text = _clean(value)
    if len(text) > _MAX_VALUE:
        more = len(text) - _MAX_VALUE
        return f"`{text[:_MAX_VALUE]}` and {more} more characters"
    return f"`{text}`"
