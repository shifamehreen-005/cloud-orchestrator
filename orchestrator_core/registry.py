from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, get_args

from pydantic import BaseModel, SecretStr


class Cost(str, Enum):
    FREE = "free"
    LOW = "low"
    PAID = "paid"


class Maturity(str, Enum):
    STABLE = "stable"
    OFFLINE_TESTED = "offline_tested"
    EXPERIMENTAL = "experimental"


@dataclass(frozen=True)
class RunContext:
    project: str
    region: str = "us-central1"
    name_prefix: str = ""
    approved: frozenset = frozenset()
    dry_run: bool = False


@dataclass(frozen=True)
class Action:
    name: str
    handler: Callable[..., Any]
    params: type
    summary: str
    cost: Cost = Cost.FREE
    maturity: Maturity = Maturity.OFFLINE_TESTED
    apis: tuple = ()
    creates: bool = True
    destructive: bool = False
    docs: tuple = ()

    @property
    def needs_approval(self) -> bool:
        return self.cost == Cost.PAID or self.destructive


_REGISTRY: dict[str, Action] = {}


def action(
    name: str,
    *,
    params: type,
    summary: str,
    cost: Cost = Cost.FREE,
    maturity: Maturity = Maturity.OFFLINE_TESTED,
    apis: tuple = (),
    creates: bool = True,
    destructive: bool = False,
    docs: tuple = (),
):
    if "." not in name:
        raise ValueError(f"action name must look like 'service.verb': {name}")
    if not (isinstance(params, type) and issubclass(params, BaseModel)):
        raise TypeError(f"{name}: params must be a pydantic BaseModel class")

    def deco(fn):
        if name in _REGISTRY:
            raise ValueError(f"duplicate action: {name}")
        _REGISTRY[name] = Action(
            name, fn, params, summary, cost, maturity, tuple(apis), creates, destructive, tuple(docs)
        )
        return fn

    return deco


def discover(package: str = "orchestrator_core.services") -> dict[str, Action]:
    pkg = importlib.import_module(package)
    for mod in pkgutil.iter_modules(pkg.__path__):
        if not mod.name.startswith("_"):
            importlib.import_module(f"{package}.{mod.name}")
    return dict(_REGISTRY)


def get(name: str) -> Action | None:
    return _REGISTRY.get(name)


def secret_fields(name: str) -> tuple[str, ...]:
    """The parameters this action's own model declares secret. Only these can hold a password."""
    found = get(name)
    if found is None:
        return ()
    return tuple(
        field.alias or key
        for key, field in found.params.model_fields.items()
        if SecretStr in (field.annotation, *get_args(field.annotation))
    )


def all_actions() -> dict[str, Action]:
    return dict(_REGISTRY)


def unregister(name: str) -> None:
    """For tests only."""
    _REGISTRY.pop(name, None)
