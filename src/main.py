import os
import yaml
import re

from src.pf_api.connect import get_app, clear, log
from src.pf_api.study_case import find_study_case_by_name, get_study_cases
from src.pf_api.commands import get_command_by_class
from src.pf_api.state import save_network_state, restore_network_state, copy_state_between_cases
from src.pf_api.extract import by_name, try_attr, resolve_terminal
from src.reporting.export_csv import ensure_dir, write_dicts
from src.metrics.line_indices import compute_line_indices
from src.studies.pf_builtin_vs import (
    get_result_file_from_cmd, export_elmres,
    export_pf_plot_as_image, create_and_show_plot, configure_command_for_plot_output, list_res_vars
)
from src.pf_api.results import snapshot_result_objects, diff_snapshots


def load_config():
    with open(os.path.join(os.path.dirname(__file__), "..", "config", "case.yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def clean_label(name: str) -> str:
    s = str(name).strip()
    s = re.sub(r"\s+P\s*[-+]?\d+(\.\d+)?\s*MW\s*$", "", s, flags=re.IGNORECASE)  # drop trailing "P 0 MW"
    s = re.sub(r"\s{2,}", " ", s)
    return s


def extract_bus_from_child_name(child_name: str) -> str | None:
    """
    Child names look like:
      "Bus 5 Base Case  P 0 MW"
    Return "Bus 5".
    """
    m = re.search(r"(Bus\s*\d+)", str(child_name))
    return m.group(1).strip() if m else None


def remap_specs_bus(specs: list[dict], bus_name: str) -> list[dict]:
    """
    Take YAML specs that hardcode name: "Bus 5"
    and rewrite name to the current bus_name for THIS child result file.
    """
    out = []
    for s in specs:
        s2 = dict(s)
        # Only remap when the spec refers to an ElmTerm bus by name
        # (your config uses pattern '*.ElmTerm' + name 'Bus 5')
        if str(s2.get("pattern", "")).lower() == "*.elmterm" and "name" in s2:
            s2["name"] = bus_name
        out.append(s2)
    return out

def find_gen_on_bus(app, bus_term):
    """
    Return the first generator (ElmSym/ElmGenstat) electrically connected to bus_term.
    """
    gens = (app.GetCalcRelevantObjects("*.ElmSym") or []) + (app.GetCalcRelevantObjects("*.ElmGenstat") or [])
    for g in gens:
        cub = try_attr(g, ["bus1", "bus", "cterm", "term", "terminal"], default=None)
        if not cub:
            continue
        t = resolve_terminal(cub)
        if t == bus_term:
            return g
        # fallback compare by name (sometimes PF gives different object refs)
        if getattr(t, "loc_name", None) == getattr(bus_term, "loc_name", None):
            return g
    return None

def total_load_demand_mw(app) -> float:
    loads = app.GetCalcRelevantObjects("*.ElmLod") or []
    total = 0.0

    for ld in loads:
        # Use robust try_attr() instead of GetAttribute("m:P")
        # Common PF measurement attr names for load active power:
        p = try_attr(ld, [
            "m:P", "m:Psum", "m:P:bus1", "m:P:term1",
            "p", "plini", "plini_a", "P"
        ], default=None)

        try:
            if p is not None:
                total += abs(float(p))
        except Exception:
            pass

    return total

def _to_float(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", ".")
    nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)
    return float(nums[-1]) if nums else None

def _elmres_load(app, res):
    # Preferred modern way
    try:
        res.Load()
        return
    except Exception:
        pass
    # Fallbacks for older scripts
    try:
        if hasattr(app, "LoadResData"):
            app.LoadResData(res)
        else:
            app.ResLoadData(res)
    except Exception:
        pass

def _elmres_get(res, row, col=None):
    """
    Robustly read ElmRes:
    - Some PF versions return (err, value)
    - Some return just value
    We return float(value) or None if err!=0 / cannot parse.
    """
    try:
        out = res.GetValue(row) if col is None else res.GetValue(row, col)
    except Exception:
        return None

    # common: (err, value)
    if isinstance(out, (list, tuple)) and len(out) == 2:
        err, val = out
        try:
            if int(err) != 0:
                return None
        except Exception:
            # if err is weird, still try value
            pass
        return _to_float(val)

    return _to_float(out)


def main():
    app = get_app()

    try:
        clear(app)
        cfg = load_config()
    except Exception as e:
        app.PrintPlain(f"ERROR during initialization: {type(e).__name__}: {e}")
        import traceback
        app.PrintPlain(traceback.format_exc())
        raise
    
    # 1) Study cases
    study_cases = get_study_cases(app)
    base_sc = study_cases[int(cfg.get("base_study_case_index", 0))]
    base_sc.Activate()
    log(app, f"Base study case: {base_sc.loc_name}")

    work_name = base_sc.loc_name + "_AUTO"
    work_sc = find_study_case_by_name(app, work_name)
    if not work_sc:
        log(app, f"Working study case '{work_name}' not found - creating it...")
        try:
            sc_folder = base_sc.GetParent()
            work_sc = sc_folder.AddCopy(base_sc, work_name)
            if work_sc:
                log(app, f"✓ Created '{work_name}' as copy of '{base_sc.loc_name}'")
            else:
                raise RuntimeError("AddCopy returned None")
        except Exception as e:
            log(app, f"✗ Automatic creation failed: {e}")
            log(app, "")
            log(app, "MANUAL FIX: In PowerFactory GUI:")
            log(app, "1. Right-click study case '01- Load Flow'")
            log(app, "2. Select 'Duplicate' or 'Copy'")
            log(app, "3. Rename to '01- Load Flow_AUTO'")
            log(app, "4. Re-run this script")
            raise RuntimeError(
                f"Could not create working study case '{work_name}' automatically.\n"
                f"Please manually duplicate '{base_sc.loc_name}' in PowerFactory."
            )
    else:
        log(app, f"Found existing working study case: {work_name}")

    log(app, f"Copying state from base case to {work_name}...")
    copy_state_between_cases(app, base_sc, work_sc)

    work_sc.Activate()
    log(app, f"Working study case: {work_sc.loc_name}")

    log(app, "Saving initial network state...")
    initial_state = save_network_state(app)
    log(app, f"State saved: {len(initial_state['loads'])} loads, {len(initial_state['generators'])} generators")

    out_dir = cfg["output"]["folder"]
    ensure_dir(out_dir)

    # 2) Commands
    ldf = get_command_by_class(app, "ComLdf")
    pv_cmd = get_command_by_class(app, "ComPvcurves")
    qv_cmd = get_command_by_class(app, "ComQvcurves")

    try:
        # 3) Base load flow
        rc = ldf.Execute()
        log(app, f"Base load flow rc={rc}")
        if rc != 0:
            raise RuntimeError("Base load flow failed; stop.")

        # 4) Line indices
        if cfg.get("line_indices", {}).get("enabled", False):
            log(app, "Computing line stability indices...")
            rows = compute_line_indices(app)
            write_dicts(os.path.join(out_dir, "line_indices.csv"), rows)
            log(app, f"Saved line_indices.csv ({len(rows)} lines)")

        # 5) PV
        pv_cfg = cfg.get("pf_commands", {}).get("pv", {})
        if pv_cfg.get("enabled", False):
            log(app, "---- Running built-in PV (ComPvcurves) ----")
            configure_command_for_plot_output(app, pv_cmd, "PV Command")

            before = snapshot_result_objects(app)
            
            base_scaled_demand_mw = total_load_demand_mw(app)
            log(app, f"[PV] Base scalable demand (from current LF state) = {base_scaled_demand_mw:.3f} MW")
            rc_pv = pv_cmd.Execute()
            crit_scaled_demand_mw = total_load_demand_mw(app)
            log(app, f"[PV] Displayed/critical demand (from post-PV state) = {crit_scaled_demand_mw:.3f} MW")

            
            log(app, f"PV Execute rc={rc_pv}")

            if rc_pv == 0:
                after = snapshot_result_objects(app)
                created, removed = diff_snapshots(before, after)

                pv_res = get_result_file_from_cmd(pv_cmd) or getattr(pv_cmd, "results", None)
                if pv_res:
                    log(app, f"Exporting PV results from: {pv_res.loc_name}")
                    export_specs = pv_cfg.get("export_specs", [])

                    if export_specs:
                        children = pv_res.GetContents("*.ElmRes") or []
                        if children:
                            all_pv_data = []
                            log(app, f"Found {len(children)} child result(s) in {pv_res.loc_name}")
                            
                            # DIAGNOSTIC: Check what variables are available in PV results
                            terms = app.GetCalcRelevantObjects("*.ElmTerm") or []
                            loads = app.GetCalcRelevantObjects("*.ElmLod") or []
                            bus5 = by_name(terms, "Bus 5")

                            if children:
                                child = children[0]  # first child

                                # ✅ IMPORTANT: load this result file before probing vars
                                if hasattr(app, "LoadResData"):
                                    app.LoadResData(child)
                                else:
                                    app.ResLoadData(child)

                                log(app, "")
                                log(app, f"DIAGNOSTIC: PV child '{child.loc_name}':")
                                
                                # Check dimensions
                                n_cols = child.GetNumberOfColumns()
                                n_rows = child.GetNumberOfRows()
                                log(app, f"  Dimensions: {n_rows} rows x {n_cols} columns")
                                
                                # Sample strategic rows to find non-zero data
                                sample_rows = [0, 1, n_rows//4, n_rows//2, 3*n_rows//4, n_rows-1]
                                log(app, f"  Sample data rows (first {min(8, n_cols)} columns):")
                                for row in sample_rows:
                                    if row >= n_rows:
                                        continue
                                    values = []
                                    for col_idx in range(min(8, n_cols)):
                                        try:
                                            # ResGetData here uses (column_index, row_index)
                                            val = app.ResGetData(child, col_idx, row)
                                            if isinstance(val, list):
                                                if len(val) == 2:
                                                    values.append(f"[scale={val[0]}, val={val[1]}]")
                                                else:
                                                    preview = val[:3]
                                                    values.append(f"list(len={len(val)}, first3={preview})")
                                            else:
                                                values.append(f"{val}")
                                        except:
                                            values.append("E")
                                    log(app, f"    Row {row:2d}: {values}")
                                
                                # Show which column is Bus 5 voltage
                                if bus5:
                                    log(app, f"  Bus 5 variables:")
                                    found = list_res_vars(app, child, bus5)
                                    for v, idx in found:
                                        # Show sample values from this column
                                        try:
                                            samples = []
                                            for r in (0, n_rows//2, n_rows-1):
                                                vv = app.ResGetData(child, idx, r)
                                                if isinstance(vv, list):
                                                    if len(vv) == 2:
                                                        samples.append(f"[scale={vv[0]}, val={vv[1]}]")
                                                    else:
                                                        samples.append(f"list len={len(vv)} head={vv[:3]}")
                                                else:
                                                    samples.append(f"{vv}")
                                            log(app, f"    {v} -> col {idx}: {samples}")
                                        except:
                                            log(app, f"    {v} -> col {idx}")
                                
                                log(app, "")
                            else:
                                log(app, "DIAGNOSTIC: No PV children found.")

                            
                            for child in children:
                                terms = app.GetCalcRelevantObjects("*.ElmTerm") or []
                                # bus name comes from YAML (your export_specs name: Bus 5)
                                bus_name = None
                                if export_specs and isinstance(export_specs, list):
                                    bus_name = export_specs[0].get("name", None)
                                bus_name = bus_name or "Bus 5"

                                bus_obj = by_name(terms, bus_name)
                                if not bus_obj:
                                    log(app, f"[PV] Cannot find ElmTerm '{bus_name}' -> PV export skipped.")
                                else:
                                    for child in children:
                                        log(app, f"[PV] Exporting from child: {child.loc_name}")
                                        _elmres_load(app, child)

                                        n_rows = child.GetNumberOfRows()
                                        if n_rows <= 0:
                                            continue

                                        # Find the voltage column for this bus
                                        vol_col = None

                                        # Try modern FindColumn if available
                                        try:
                                            if hasattr(child, "FindColumn"):
                                                vol_col = child.FindColumn(bus_obj, "m:u")
                                        except Exception:
                                            vol_col = None

                                        # Fallback: your existing helper that already worked before
                                        if vol_col is None or (isinstance(vol_col, int) and vol_col < 0):
                                            try:
                                                for v, idx in (list_res_vars(app, child, bus_obj) or []):
                                                    if str(v).strip().lower() == "m:u":
                                                        vol_col = idx
                                                        break
                                            except Exception:
                                                vol_col = None

                                        if vol_col is None:
                                            log(app, f"[PV] Could not locate voltage column for {bus_name} in '{child.loc_name}'")
                                            continue

                                        # Read x-axis (MW) and y-axis (Voltage)
                                        for r in range(n_rows):
                                            p_mw = _elmres_get(child, r, None)       # x-axis (MW in PF PV plot)
                                            v_pu = _elmres_get(child, r, vol_col)    # voltage column

                                            if p_mw is None or v_pu is None:
                                                continue

                                            all_pv_data.append({
                                                "Scenario": clean_label(child.loc_name),
                                                "Power_MW": p_mw,
                                                "Voltage_pu": v_pu,
                                            })

                            write_dicts(os.path.join(out_dir, "pv_results.csv"), all_pv_data)
                            log(app, f"Saved pv_results.csv ({len(all_pv_data)} rows)")
                        else:
                            pv_data = export_elmres(app, pv_res, export_specs)
                            write_dicts(os.path.join(out_dir, "pv_results.csv"), pv_data)
                            log(app, f"Saved pv_results.csv ({len(pv_data)} rows)")
                            
                    # Export PV plot
                    pv_plot_path = os.path.join(out_dir, "pv_plot.png")
                    if not export_pf_plot_as_image(app, pv_plot_path, "PV"):
                        plot = create_and_show_plot(app, pv_res, "pv")
                        export_pf_plot_as_image(app, pv_plot_path, "PV")
                else:
                    log(app, "Warning: No result file found from PV command")

        # 6) QV  (FIXED: export the bus that matches each child)
        qv_cfg = cfg.get("pf_commands", {}).get("qv", {})
        if qv_cfg.get("enabled", False):
            log(app, "---- Running built-in QV (ComQvcurves) ----")
            configure_command_for_plot_output(app, qv_cmd, "QV Command")

            before = snapshot_result_objects(app)
            rc_qv = qv_cmd.Execute()
            log(app, f"QV Execute rc={rc_qv}")

            if rc_qv == 0:
                qv_res = get_result_file_from_cmd(qv_cmd) or getattr(qv_cmd, "results", None)
                if not qv_res:
                    log(app, "Warning: No result file found from QV command")
                else:
                    log(app, f"Exporting QV results from: {qv_res.loc_name}")
                    base_specs = qv_cfg.get("export_specs", [])
                    if not base_specs:
                        log(app, "No export_specs defined for QV in config")
                    else:
                        def _load_res(app, res):
                            if hasattr(app, "LoadResData"):
                                app.LoadResData(res)
                            else:
                                app.ResLoadData(res)

                        def _num(x):
                            # robust conversion: float | [x,y] | "0,53" | "[scale=..., val=...]" etc.
                            if x is None:
                                raise ValueError("None")
                            if isinstance(x, (list, tuple)) and len(x) == 2:
                                x = x[1]  # take value
                            if isinstance(x, str):
                                txt = x.strip().replace(",", ".")
                                m = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", txt)
                                if not m:
                                    raise ValueError(f"no number in '{x}'")
                                return float(m[-1])
                            return float(x)

                        def _cell_value(cell):
                            # returns (x, y) if list-like else (None, scalar)
                            if isinstance(cell, (list, tuple)) and len(cell) == 2:
                                return cell[0], cell[1]
                            return None, cell

                        log(app, f"[QV] Result object: {qv_res.loc_name}")
                        try:
                            log(app, f"[QV] Class: {qv_res.GetClassName()}")
                        except Exception:
                            pass

                        # 1) Find ElmRes children robustly (direct + recursive + self)
                        children = []
                        try:
                            children = qv_res.GetContents("*.ElmRes") or []
                        except Exception as e:
                            log(app, f"[QV] GetContents('*.ElmRes') failed: {e}")

                        # try recursive if supported
                        if not children:
                            try:
                                children = qv_res.GetContents("*.ElmRes", 1) or []
                            except TypeError:
                                pass
                            except Exception as e:
                                log(app, f"[QV] GetContents('*.ElmRes',1) failed: {e}")

                        # if qv_res itself is ElmRes
                        if not children:
                            try:
                                if str(qv_res.GetClassName()).lower() == "elmres":
                                    children = [qv_res]
                            except Exception:
                                pass

                        log(app, f"[QV] Found {len(children)} ElmRes child(ren)")

                        if not children:
                            raise RuntimeError(
                                "QV export: found 0 ElmRes children under the QV result object. "
                                "So nothing can be exported. (Your get_result_file_from_cmd likely points to the wrong container.)"
                            )

                        all_qv_data = []

                        def sample_col(res, n_rows, c, n=20):
                            vals = []
                            step = max(1, n_rows // n)
                            for r in range(0, n_rows, step):
                                try:
                                    cell = res.GetValue(r, c)  # row, col
                                    _, y = _cell_value(cell)
                                    vals.append(_num(y))
                                except Exception:
                                    pass
                            return vals

                        for child in children:
                            
                            def _pf_float(v):
                                """Robust float parsing for PF cell content."""
                                if v is None:
                                    return None
                                # nested list edge-case
                                if isinstance(v, (list, tuple)) and len(v) == 2 and not isinstance(v[0], (int, float, str)):
                                    v = v[0]
                                if isinstance(v, (int, float)):
                                    return float(v)
                                s = str(v).strip().replace(",", ".")
                                nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)
                                return float(nums[-1]) if nums else None

                            # --- QV EXPORT: each row has ONE cell that is [Voltage_pu, Q_Mvar] ---
                            if hasattr(app, "LoadResData"):
                                app.LoadResData(child)
                            else:
                                app.ResLoadData(child)

                            n_rows = child.GetNumberOfRows()
                            if n_rows <= 0:
                                continue

                            # Each QV child typically has:
                            #   x-axis = Voltage (pu)  -> GetValue(row)  (no col)
                            #   y-axis = Q (Mvar)      -> GetValue(row, 0)

                            for r in range(n_rows):
                                v_pu = _elmres_get(child, r, None)   # x-axis
                                q_mv = _elmres_get(child, r, 0)      # only curve column

                                if v_pu is None or q_mv is None:
                                    continue

                                all_qv_data.append({
                                    "Scenario": clean_label(child.loc_name),
                                    "Voltage_pu": v_pu,
                                    "Q_Mvar": q_mv,
                                })




                        log(app, f"[QV] Total exported rows: {len(all_qv_data)}")
                        write_dicts(os.path.join(out_dir, "qv_results.csv"), all_qv_data)
                        log(app, f"Saved qv_results.csv ({len(all_qv_data)} rows)")



                    # Export QV plot
                    qv_plot_path = os.path.join(out_dir, "qv_plot.png")
                    if not export_pf_plot_as_image(app, qv_plot_path, "QV"):
                        plot = create_and_show_plot(app, qv_res, "qv")
                        export_pf_plot_as_image(app, qv_plot_path, "QV")

    finally:
        log(app, "\n" + "=" * 60)
        log(app, "Restoring original network state...")
        try:
            restore_network_state(app, initial_state)
            log(app, "✓ Network state restored to initial values")
        except Exception as e:
            log(app, f"✗ Warning: Could not fully restore state: {e}")
        log(app, "=" * 60)

    app.PrintPlain("Done.")


if __name__ == "__main__":
    main()
