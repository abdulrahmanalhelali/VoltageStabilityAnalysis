"""
State management utilities for saving and restoring PowerFactory study case values.

Key fix vs your current version:
- Saves/restores outserv for the elements you actually toggle during contingencies:
  lines (ElmLne), transformers (ElmTr2/ElmTr3), shunts (ElmShnt), plus loads and generators.
- Uses SetAttribute/GetAttribute when available (more reliable than direct assignment).
- Remembers which attribute name worked (e.g., "outserv" vs "e:outserv") and tries it first on restore.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple


# ----------------------------
# Low-level safe PF accessors
# ----------------------------

def _log(app, msg: str) -> None:
    try:
        app.PrintPlain(msg)
    except Exception:
        print(msg)


def _get_attr(obj: Any, attr: str) -> Any:
    """Try PF GetAttribute, else Python getattr."""
    if obj is None:
        raise AttributeError("obj is None")
    if hasattr(obj, "GetAttribute"):
        return obj.GetAttribute(attr)
    return getattr(obj, attr)


def _set_attr(obj: Any, attr: str, value: Any) -> None:
    """Try PF SetAttribute, else Python setattr."""
    if obj is None:
        raise AttributeError("obj is None")
    if hasattr(obj, "SetAttribute"):
        obj.SetAttribute(attr, value)
        return
    setattr(obj, attr, value)


def _read_first(obj: Any, candidates: List[str]) -> Tuple[Optional[str], Any]:
    """
    Return (attr_name_that_worked, value). If none works, (None, None).
    """
    for a in candidates:
        try:
            return a, _get_attr(obj, a)
        except Exception:
            continue
    return None, None


def _write_first(obj: Any, preferred: Optional[str], candidates: List[str], value: Any) -> bool:
    """
    Try setting preferred attr first, then candidates. Returns True if success.
    """
    tried: List[str] = []
    if preferred:
        tried.append(preferred)
        try:
            _set_attr(obj, preferred, value)
            return True
        except Exception:
            pass

    for a in candidates:
        if a in tried:
            continue
        try:
            _set_attr(obj, a, value)
            return True
        except Exception:
            continue
    return False


def _as_int01(v: Any) -> int:
    try:
        return 1 if int(v) != 0 else 0
    except Exception:
        return 0


# ----------------------------
# Save / Restore implementation
# ----------------------------

# Candidate attribute names per type (PF versions differ)
_OUTSERV_CANDS = ["outserv", "e:outserv"]

_LOAD_ATTRS = {
    "plini": ["plini", "plini_a", "p", "P"],
    "qlini": ["qlini", "qlini_a", "q", "Q"],
    "scale0": ["scale0"],  # only if exists
}

_GEN_ATTRS = {
    "pgini": ["pgini", "pgini_a", "p", "P"],
    "qgini": ["qgini", "qgini_a", "q", "Q"],
    "av_mode": ["av_mode"],  # only if exists
}


def save_network_state(app) -> Dict[str, Any]:
    """
    Capture current state of loads, generators, lines, transformers, shunts.
    Returns a dictionary that can be used to restore state later.
    """
    state: Dict[str, Any] = {
        "loads": [],
        "generators": [],
        "lines": [],
        "trafos2": [],
        "trafos3": [],
        "shunts": [],
    }

    # ---------- Loads ----------
    loads = app.GetCalcRelevantObjects("*.ElmLod") or []
    for ld in loads:
        try:
            out_attr, out_val = _read_first(ld, _OUTSERV_CANDS)
            rec = {
                "obj": ld,
                "loc_name": getattr(ld, "loc_name", ""),
                "class": getattr(ld, "GetClassName", lambda: "")(),
                "outserv": {"attr": out_attr, "value": _as_int01(out_val)},
                "attrs": {},
            }
            for key, cands in _LOAD_ATTRS.items():
                a, v = _read_first(ld, cands)
                if a is not None:
                    rec["attrs"][key] = {"attr": a, "value": v}
            state["loads"].append(rec)
        except Exception as e:
            _log(app, f"Warning: Could not save load '{getattr(ld,'loc_name','?')}': {e}")

    # ---------- Generators (ElmSym + ElmGenstat) ----------
    gens = (app.GetCalcRelevantObjects("*.ElmSym") or []) + (app.GetCalcRelevantObjects("*.ElmGenstat") or [])
    for g in gens:
        try:
            out_attr, out_val = _read_first(g, _OUTSERV_CANDS)
            rec = {
                "obj": g,
                "loc_name": getattr(g, "loc_name", ""),
                "class": getattr(g, "GetClassName", lambda: "")(),
                "outserv": {"attr": out_attr, "value": _as_int01(out_val)},
                "attrs": {},
            }
            for key, cands in _GEN_ATTRS.items():
                a, v = _read_first(g, cands)
                if a is not None:
                    rec["attrs"][key] = {"attr": a, "value": v}
            state["generators"].append(rec)
        except Exception as e:
            _log(app, f"Warning: Could not save generator '{getattr(g,'loc_name','?')}': {e}")

    # ---------- Lines ----------
    lines = app.GetCalcRelevantObjects("*.ElmLne") or []
    for ln in lines:
        try:
            out_attr, out_val = _read_first(ln, _OUTSERV_CANDS)
            state["lines"].append({
                "obj": ln,
                "loc_name": getattr(ln, "loc_name", ""),
                "outserv": {"attr": out_attr, "value": _as_int01(out_val)},
            })
        except Exception as e:
            _log(app, f"Warning: Could not save line '{getattr(ln,'loc_name','?')}': {e}")

    # ---------- Transformers (2-winding) ----------
    tr2s = app.GetCalcRelevantObjects("*.ElmTr2") or []
    for tr in tr2s:
        try:
            out_attr, out_val = _read_first(tr, _OUTSERV_CANDS)
            state["trafos2"].append({
                "obj": tr,
                "loc_name": getattr(tr, "loc_name", ""),
                "outserv": {"attr": out_attr, "value": _as_int01(out_val)},
            })
        except Exception as e:
            _log(app, f"Warning: Could not save trafo2 '{getattr(tr,'loc_name','?')}': {e}")

    # ---------- Transformers (3-winding) ----------
    tr3s = app.GetCalcRelevantObjects("*.ElmTr3") or []
    for tr in tr3s:
        try:
            out_attr, out_val = _read_first(tr, _OUTSERV_CANDS)
            state["trafos3"].append({
                "obj": tr,
                "loc_name": getattr(tr, "loc_name", ""),
                "outserv": {"attr": out_attr, "value": _as_int01(out_val)},
            })
        except Exception as e:
            _log(app, f"Warning: Could not save trafo3 '{getattr(tr,'loc_name','?')}': {e}")

    # ---------- Shunts (optional but safe) ----------
    shs = app.GetCalcRelevantObjects("*.ElmShnt") or []
    for sh in shs:
        try:
            out_attr, out_val = _read_first(sh, _OUTSERV_CANDS)
            state["shunts"].append({
                "obj": sh,
                "loc_name": getattr(sh, "loc_name", ""),
                "outserv": {"attr": out_attr, "value": _as_int01(out_val)},
            })
        except Exception as e:
            _log(app, f"Warning: Could not save shunt '{getattr(sh,'loc_name','?')}': {e}")

    return state


def restore_network_state(app, state: Dict[str, Any]) -> None:
    """
    Restore network to previously saved state.
    """
    if not state:
        _log(app, "Warning: restore_network_state called with empty state.")
        return

    # Helper to restore outserv quickly
    def _restore_outserv(rec: Dict[str, Any]) -> None:
        obj = rec.get("obj")
        out = rec.get("outserv", {})
        preferred = out.get("attr")
        value = _as_int01(out.get("value", 0))
        ok = _write_first(obj, preferred, _OUTSERV_CANDS, value)
        if not ok:
            raise RuntimeError(f"Cannot restore outserv={value} on {getattr(obj,'loc_name','?')}")

    # ---------- Restore loads ----------
    for rec in state.get("loads", []):
        try:
            obj = rec.get("obj")
            if obj is None:
                continue

            # outserv first (topology-affecting)
            _restore_outserv(rec)

            # then numeric attrs
            attrs = rec.get("attrs", {})
            for key, pack in attrs.items():
                preferred = pack.get("attr")
                val = pack.get("value")

                if key == "plini":
                    cands = _LOAD_ATTRS["plini"]
                elif key == "qlini":
                    cands = _LOAD_ATTRS["qlini"]
                elif key == "scale0":
                    cands = _LOAD_ATTRS["scale0"]
                else:
                    cands = [preferred] if preferred else []

                if preferred is None and not cands:
                    continue

                _write_first(obj, preferred, cands, val)
        except Exception as e:
            _log(app, f"Warning: Could not restore load '{rec.get('loc_name','?')}': {e}")

    # ---------- Restore generators ----------
    for rec in state.get("generators", []):
        try:
            obj = rec.get("obj")
            if obj is None:
                continue

            _restore_outserv(rec)

            attrs = rec.get("attrs", {})
            for key, pack in attrs.items():
                preferred = pack.get("attr")
                val = pack.get("value")

                if key == "pgini":
                    cands = _GEN_ATTRS["pgini"]
                elif key == "qgini":
                    cands = _GEN_ATTRS["qgini"]
                elif key == "av_mode":
                    cands = _GEN_ATTRS["av_mode"]
                else:
                    cands = [preferred] if preferred else []

                if preferred is None and not cands:
                    continue

                _write_first(obj, preferred, cands, val)
        except Exception as e:
            _log(app, f"Warning: Could not restore generator '{rec.get('loc_name','?')}': {e}")

    # ---------- Restore lines / trafos / shunts outserv ----------
    for bucket in ("lines", "trafos2", "trafos3", "shunts"):
        for rec in state.get(bucket, []):
            try:
                _restore_outserv(rec)
            except Exception as e:
                _log(app, f"Warning: Could not restore {bucket[:-1]} '{rec.get('loc_name','?')}': {e}")


def copy_state_between_cases(app, source_case, target_case) -> None:
    """
    Copy network state from source study case to target study case.
    """
    source_case.Activate()
    src_state = save_network_state(app)

    target_case.Activate()
    restore_network_state(app, src_state)

    _log(app, f"State copied from '{source_case.loc_name}' to '{target_case.loc_name}'")
