"""What was really built in this chat. Worked out from worker results, never from anyone's words."""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

from orchestrator_core.costs import removes, tier
from orchestrator_core.plain_words import type_name
from orchestrator_core.registry import get

# Google takes these over and works on after we stop looking.
_JOBS = {
    "cloud_deploy.promote_release", "cloud_deploy.rollback", "dataflow.launch_flex_template",
    "dataproc.submit_pyspark_batch", "vertex.batch_predict", "vertex.train_custom",
}
# The handlers say these in the message.
_UNFINISHED = re.compile(r"\bnot finished yet\b|\bcancel requested\b", re.I)
_ALREADY_GONE = re.compile(r"\balready (?:absent|gone)\b", re.I)
_NOT_SAVED = re.compile(r"\byour new password was not saved\b", re.I)
_KEPT = {"created", "exists_owned", "updated", "ok"}
_LEFT = {"partly", "unsure"}


def already_gone(item: Mapping[str, Any]) -> bool:
    """True when there was nothing to delete."""
    return bool(_ALREADY_GONE.search(str(item.get("message") or ""))) and removes(str(item.get("action") or ""))


def outcome(item: Mapping[str, Any]) -> str:
    """removed, gone (there was nothing to delete), asked (Google is not done yet), not_saved (it was already
    there and the new password was dropped), partly (the step failed, but the piece is there), unsure (nobody
    knows if it was made), or "" for the rest."""
    status, action = str(item.get("status") or ""), str(item.get("action") or "")
    if status == "failed" and (left := left_behind(item)):
        return left
    if already_gone(item):
        return "gone"
    if status == "deleted":
        return "removed"
    if status in {"created", "updated"} and (action in _JOBS or _UNFINISHED.search(str(item.get("message") or ""))):
        return "asked"
    if status == "exists_owned" and _NOT_SAVED.search(str(item.get("message") or "")):
        return "not_saved"
    return ""


def left_behind(item: Mapping[str, Any]) -> str:
    """partly, unsure or "". The worker notes it on a step that failed."""
    details = item.get("details")
    left = item.get("left") or (details.get("left") if isinstance(details, Mapping) else "")
    return str(left) if left in ("partly", "unsure") else ""


def _dry(item: Mapping[str, Any]) -> bool:
    details = item.get("details")
    return isinstance(details, Mapping) and bool(details.get("dry_run"))


def _kind(action: str) -> tuple[str, str]:
    """storage.create_bucket and storage.delete_bucket are about the same kind of piece."""
    service, _, verb = action.partition(".")
    same = {"dataflow.launch_flex_template": "job", "storage.upload_blob": "file", "storage.set_public_read": "bucket"}
    return service, same.get(action) or verb.rsplit("_", 1)[-1]


def _same_name(a: str, b: str) -> bool:
    return a == b or a.endswith(f"/{b}") or b.endswith(f"/{a}")


_HOLDS = {"bucket": "storage", "topic": "pubsub", "secret": "secret_manager"}


def _went(piece: Mapping[str, Any], delete: Mapping[str, Any]) -> bool:
    """True when this delete took the piece away, or the piece that holds it."""
    kind, gone = _kind(str(piece.get("action") or "")), _kind(str(delete.get("action") or ""))
    name, taken = str(piece.get("resource") or ""), str(delete.get("resource") or "")
    if piece.get("action") == "iam.grant_resource_role":  # Access to a bucket goes with the bucket.
        about, _, on = name.partition(":")
        return bool(on) and on == taken and gone == (_HOLDS.get(about), about)
    if not name or not taken or kind[0] != gone[0]:
        return False
    if kind == gone and _same_name(name, taken):
        return True
    return piece.get("inside") == taken or bool(re.search(rf"(?:^|[/:]){re.escape(taken)}[/.:]", name))


def after(pieces: Iterable[Mapping[str, Any]], results: Iterable[Mapping[str, Any]], steps: Iterable[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """The list after one more run. A delete takes its piece off and leaves a "deleted" line in its place."""
    kept = [dict(piece) for piece in pieces]
    for item in results:
        status, action, resource = (str(item.get(key) or "") for key in ("status", "action", "resource"))
        became = outcome(item)
        if _dry(item) or (status not in _KEPT and status != "deleted" and became not in _LEFT):
            continue
        entry: dict[str, Any] = {"action": action, "resource": resource, "status": status}
        if became in _LEFT:
            entry["left"] = became
        if item.get("message"):
            entry["message"] = str(item["message"])
        open_now = _opened(item)
        if open_now:
            entry["public"] = True
        if became in {"removed", "gone"}:
            left = [p for p in kept if not _went(p, entry)]
            if became == "removed" or len(left) < len(kept):
                took = [f"{p['action']}:{p.get('resource')}" for p in kept if p not in left and p.get("status") != "deleted"]
                took = [name for name in took if _kind(name.partition(":")[0]) != _kind(action) and not name.startswith("iam.grant")]
                left.append({**entry, "status": "deleted", "message": "", **({"took": took} if took else {})})
            kept = left
            continue
        granted = action in _GRANTS  # Two people on one bucket are two lines.
        there = next(
            (p for p in kept if p["action"] == action and p.get("resource") == resource
             and (not granted or p.get("message") == entry.get("message"))), None,
        )
        if there is not None and open_now is not None:
            there["public"] = open_now
        if there is not None and (there["status"] == "created" or there.get("left")) and status != "created":
            continue  # Still the piece this chat made, or left half made.
        if inside := _inside(action, resource, steps):
            entry["inside"] = inside
        same_piece = [p for p in kept if p.get("status") == "deleted" and _kind(p["action"]) == _kind(action) and _went(p, entry)]
        kept = [p for p in kept if p is not there and not (status == "created" and p in same_piece)]
        kept.append(entry)
    return kept


_GRANTS = {"iam.grant_role", "iam.grant_resource_role"}
_GRANTED = re.compile(r"^granted (\S+) to (\S+)$")


def _opened(item: Mapping[str, Any]) -> Optional[bool]:
    """True when this step left the piece open to everyone, False when it closed it, None when it says nothing."""
    if item.get("action") == "storage.set_public_read":
        return True
    details = item.get("details")
    public = details.get("public") if isinstance(details, Mapping) and item.get("action") == "cloud_run.deploy_service" else None
    return public if isinstance(public, bool) else None


def access(pieces: Iterable[Mapping[str, Any]], language: str = "en") -> str:
    """Who was given access in this chat, or "" when nobody was."""
    from orchestrator_core.plan_facts import granted_text

    es, said = language == "es", []
    for piece in pieces:
        action, resource, status = (str(piece.get(key) or "") for key in ("action", "resource", "status"))
        if piece.get("public") and status in _KEPT:
            said.append(f"cualquier persona en internet puede abrir `{resource}`" if es else f"anyone on the internet can open `{resource}`")
        elif action in _GRANTS and status == "updated" and (given := _GRANTED.match(str(piece.get("message") or ""))):
            kind, _, name = resource.partition(":") if action == "iam.grant_resource_role" else ("", "", "")
            said.append(granted_text(given[2], given[1], kind, name, language))
    if not said:
        return ""
    return f"{'Acceso dado en este chat' if es else 'Access given in this chat'}: {'; '.join(dict.fromkeys(said))}."


def _inside(action: str, resource: str, steps: Iterable[Mapping[str, Any]]) -> str:
    """The database server a SQL database or user lives on. The result does not name it."""
    if action not in {"cloud_sql.create_database", "cloud_sql.create_user"}:
        return ""
    for step in steps:
        params = step.get("params") or {}
        if step.get("action") == action and resource in (params.get("database"), params.get("username")):
            return str(params.get("instance") or "")
    return ""


def there(pieces: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The entries that are not a delete, with the half made ones."""
    return [dict(p) for p in pieces if (str(p.get("status") or "") in _KEPT or outcome(p) in _LEFT) and not removes(str(p.get("action") or ""))]


def was_built(item: Mapping[str, Any]) -> bool:
    """Made in this chat and finished. Not a check, not a setting, and not something that was already there."""
    action = get(str(item.get("action") or ""))
    return item.get("status") == "created" and not outcome(item) and bool(action is None or action.creates)


def line(pieces: Iterable[Mapping[str, Any]], language: str = "en") -> str:
    """The one line that ends an answer."""
    pieces = list(pieces)
    es = language == "es"
    asked = [p for p in pieces if outcome(p) == "asked"]
    left = [p for p in pieces if outcome(p) in _LEFT]
    said = {"partly": "quedó a medias" if es else "partly set up", "unsure": "sin confirmar, revisa Google Cloud" if es else "not sure, check Google Cloud"}
    made = ", ".join(filter(None, [
        _names([p for p in pieces if was_built(p)], language),
        *(f"{_names([p], language)} ({said[outcome(p)]})" for p in left),
    ]))
    removed = _names([p for p in pieces if p.get("status") == "deleted"], language)
    started = _names([p for p in asked if not removes(str(p.get("action")))], language)
    leaving = _names([p for p in asked if removes(str(p.get("action")))], language)
    if not made:
        made = ("nada que siga ahí" if es else "nothing that is still there") if removed else ("nada todavía" if es else "nothing yet")
    parts = [f"{'Construido en este chat' if es else 'Built in this chat'}: {made}."]
    if any(tier(str(p.get("action"))) == "paid" for p in left):
        parts.append("Lo que quedó a medias también puede costar dinero." if es else "What isn't finished can still cost money.")
    if started:
        parts.append(f"{'Pedido, sin terminar la última vez que miré' if es else 'Asked for, not finished when I last looked'}: {started}.")
    if leaving:
        parts.append(f"{'Borrado pedido, sin terminar la última vez que miré' if es else 'Removal asked for, not finished when I last looked'}: {leaving}.")
    if removed:
        parts.append(f"{'Quitado' if es else 'Removed'}: {removed}.")
    return " ".join(parts)


def _names(pieces: list[Mapping[str, Any]], language: str) -> str:
    names = [str(p.get("resource") or "") or type_name(str(p.get("action") or ""), language) for p in pieces]
    return ", ".join(f"`{name}`" for name in dict.fromkeys(names))
