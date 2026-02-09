from __future__ import annotations

import re
from typing import Any, List, Set

from src.pf_api.extract import try_attr, resolve_terminal

_BUS_RE = re.compile(r"(?i)\bBus\s*(\d+)\b")


def canonical_bus_name(name: str) -> str:
    """
    Normalizes bus names to 'Bus N' when possible.
    This makes parsing consistent across:
      - ElmTerm.loc_name
      - ElmRes child names like 'Bus 5 Base Case ...'
    """
    s = str(name or "").strip()
    m = _BUS_RE.search(s)
    if m:
        return f"Bus {int(m.group(1))}"
    return s


def _obj_terminal(obj: Any):
    """
    Get the terminal (ElmTerm) a PF object is connected to, robustly.
    """
    cub = try_attr(obj, ["bus1", "bus", "cterm", "term", "terminal", "tbus"], default=None)
    if not cub:
        return None
    return resolve_terminal(cub)


def get_bus_terms(app, bus_name_regex: str = r"(?i)^bus\s*\d+\b") -> List[Any]:
    """
    Returns ElmTerm buses (matching 'Bus N' by default). If none match, returns all ElmTerm.
    """
    terms = app.GetCalcRelevantObjects("*.ElmTerm") or []
    rx = re.compile(bus_name_regex)

    buses = [t for t in terms if rx.search(str(getattr(t, "loc_name", "") or "").strip())]
    buses.sort(key=lambda x: canonical_bus_name(getattr(x, "loc_name", "")))

    return buses if buses else terms


def get_generator_bus_names(app, include_external_grids: bool = True) -> Set[str]:
    """
    Returns canonical bus names that have a generator connected:
      - ElmSym, ElmGenstat
      - optionally ElmXnet (external grid / slack-like)
    """
    classes = ["*.ElmSym", "*.ElmGenstat"]
    if include_external_grids:
        classes.append("*.ElmXnet")

    gen_bus: Set[str] = set()
    for cls in classes:
        for g in (app.GetCalcRelevantObjects(cls) or []):
            t = _obj_terminal(g)
            if not t:
                continue
            gen_bus.add(canonical_bus_name(getattr(t, "loc_name", "")))

    return gen_bus


def get_non_generator_bus_terms(
    app,
    bus_name_regex: str = r"(?i)^bus\s*\d+\b",
    include_external_grids: bool = True,
) -> List[Any]:
    """
    Returns ElmTerm buses excluding any bus that has a generator connected.
    """
    gen_buses = get_generator_bus_names(app, include_external_grids=include_external_grids)
    buses = get_bus_terms(app, bus_name_regex=bus_name_regex)

    out = [
        t for t in buses
        if canonical_bus_name(getattr(t, "loc_name", "")) not in gen_buses
    ]
    out.sort(key=lambda x: canonical_bus_name(getattr(x, "loc_name", "")))
    return out
