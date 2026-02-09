import os
import yaml
import re

from src.pf_api.connect import get_app, clear, log
from src.pf_api.study_case import find_study_case_by_name, get_study_cases
from src.pf_api.commands import get_command_by_class
from src.pf_api.state import save_network_state, restore_network_state, copy_state_between_cases
from src.pf_api.extract import by_name, try_attr, resolve_terminal
from src.pf_api.bus_filters import get_non_generator_bus_terms, get_generator_bus_names
from src.reporting.export_csv import ensure_dir, write_dicts
from src.metrics.line_indices import compute_line_indices
from src.studies.pf_builtin_vs import (
    get_result_file_from_cmd, export_elmres,
    export_pf_plot_as_image, create_and_show_plot, configure_command_for_plot_output, list_res_vars
)
from src.pf_api.results import snapshot_result_objects, diff_snapshots
from pathlib import Path
from src.metrics.vsm_vqvi import compute_vsm_from_pv_csv, compute_vqvi_from_qv_csv
import pandas as pd
from src.metrics.vsm_vqvi import postprocess_vqvi_all
from src.metrics.vqvi_contingency import build_contingencies, run_qv_all_contingencies
from src.metrics.line_indices_contingency import (
    run_line_indices_all_contingencies,
    postprocess_line_indices_all,
    reorder_line_indices_df,
    sort_line_indices_by_contingency_then_line,
)

from src.metrics.vsm_contingency import run_vsm_all_contingencies, postprocess_vsm_all

from src.metrics.pv_postprocess import build_outputs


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

def total_load_nominal_mw(app) -> float:
    loads = app.GetCalcRelevantObjects("*.ElmLod") or []
    total = 0.0
    for ld in loads:
        # prefer nominal setpoints (do NOT use m:P here)
        p = try_attr(ld, ["plini", "plini_a", "p", "P"], default=None)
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

def _get_elmres_children(res):
    """Return ElmRes children if res is a container; otherwise return [res] if res is ElmRes."""
    children = []
    try:
        children = res.GetContents("*.ElmRes") or []
    except Exception:
        pass

    if not children:
        try:
            children = res.GetContents("*.ElmRes", 1) or []
        except Exception:
            pass

    if not children:
        try:
            if str(res.GetClassName()).lower() == "elmres":
                children = [res]
        except Exception:
            pass

    return children


def _find_voltage_col(app, child, bus_obj):
    """Find column index for bus voltage m:u in an ElmRes child."""
    # Try PF built-in FindColumn if available
    try:
        if hasattr(child, "FindColumn"):
            idx = child.FindColumn(bus_obj, "m:u")
            if isinstance(idx, int) and idx >= 0:
                return idx
    except Exception:
        pass

    # Fallback to your existing variable lister
    try:
        for v, idx in (list_res_vars(app, child, bus_obj) or []):
            if str(v).strip().lower() == "m:u":
                return idx
    except Exception:
        pass

    return None

def parse_bus_contingency(name: str) -> tuple[str, str]:
    s = str(name).strip()

    # Bus: "Bus 5"
    m_bus = re.search(r"(?i)\bBus\s*\d+\b", s)
    bus = m_bus.group(0).strip() if m_bus else "Bus?"

    # Contingency: remove bus + trailing "P xx MW"
    cont = re.sub(r"(?i)\bBus\s*\d+\b", "", s).strip()
    cont = re.sub(r"(?i)\s+P\s*[-+]?\d+(\.\d+)?\s*MW\s*$", "", cont).strip()
    cont = re.sub(r"\s{2,}", " ", cont).strip()

    # normalize base naming
    if cont.lower() in ["base", "basecase", "base case", "base_case"]:
        cont = "Base Case"
    return bus, cont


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

    out_dir = cfg["output"]["folder"]        # string (used by ensure_dir + os.path.join)
    ensure_dir(out_dir)

    out_path = Path(out_dir)                # Path (used by / operator)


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
        # -------------------- BUS FILTER (exclude generator buses globally) --------------------
        gen_bus_names = get_generator_bus_names(app, include_external_grids=True)
        non_gen_bus_terms = get_non_generator_bus_terms(app, include_external_grids=True)

        log(app, f"[BUS FILTER] generator-connected buses excluded: {len(gen_bus_names)}")
        log(app, f"[BUS FILTER] non-generator buses used: {len(non_gen_bus_terms)}")
        # --------------------------------------------------------------------------------------

        test_rows = compute_line_indices(app) or []
        log(app, f"[LineIdx] Base compute_line_indices() rows = {len(test_rows)}")
        if test_rows:
            log(app, f"[LineIdx] Sample keys: {list(test_rows[0].keys())}")

                # >>> CAPTURE P0 HERE (operating point), BEFORE PV/QV change anything <<<
        p0_mw = total_load_nominal_mw(app)
        log(app, f"[OPERATING POINT] P0_nominal = {p0_mw:.3f} MW")

        # Optional safety: save a clean post-LDF state you can restore to
        state_after_ldf = save_network_state(app)
        # 4) Line indices
        if cfg.get("line_indices", {}).get("enabled", False):
            log(app, "Computing line stability indices...")
            rows = compute_line_indices(app) or []
            for r in rows:
                r["Contingency"] = "Base Case"

            df_li = reorder_line_indices_df(pd.DataFrame(rows))
            df_li.to_csv(os.path.join(out_dir, "line_indices.csv"), index=False)

            log(app, f"Saved line_indices.csv ({len(rows)} lines)")

        # 5) PV
        pv_cfg = cfg.get("pf_commands", {}).get("pv", {})
        if pv_cfg.get("enabled", False):
            log(app, "---- Running built-in PV (ComPvcurves) ----")
            configure_command_for_plot_output(app, pv_cmd, "PV Command")
            
            before = snapshot_result_objects(app)
            
            base_scaled_demand_mw = total_load_nominal_mw(app)
            log(app, f"[PV] Base scalable demand (from current LF state) = {base_scaled_demand_mw:.3f} MW")
            rc_pv = pv_cmd.Execute()
            if(rc_pv == 0):
                rows_stress = compute_line_indices(app) or []
                for r in rows_stress:
                    r["Contingency"] = "PV End State"   # unified naming

                df_pv_end = reorder_line_indices_df(pd.DataFrame(rows_stress))
                df_pv_end.to_csv(os.path.join(out_dir, "line_indices_pv_end_state.csv"), index=False)

                log(app, f"Saved line_indices_pv_end_state.csv ({len(rows_stress)} lines)")
            else:  
                log(app, f"Could not save line_indices_pv_end_state.csv because PV rc_pv={rc_pv}")

            crit_scaled_demand_mw = total_load_nominal_mw(app)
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
                        pv_res = get_result_file_from_cmd(pv_cmd) or getattr(pv_cmd, "results", None)
                        if pv_res:
                            log(app, f"Exporting PV results from: {pv_res.loc_name}")

                            children = _get_elmres_children(pv_res)
                            log(app, f"[PV] Found {len(children)} ElmRes child(ren)")

                            if not children:
                                log(app, "[PV] No ElmRes children found -> cannot export PV")
                            else:
                                # Use only NON-generator buses everywhere (PV export)
                                bus_terms = non_gen_bus_terms

                                all_pv_data = []

                                for child in children:
                                    log(app, f"[PV] Processing child: {child.loc_name}")
                                    _elmres_load(app, child)

                                    n_rows = child.GetNumberOfRows()
                                    if n_rows <= 0:
                                        continue

                                    # Read PV x-axis directly from the result file (no hardcode):
                                    # In many PF versions: child.GetValue(row) gives the x-axis values.
                                    x_axis = [_elmres_get(child, r, None) for r in range(n_rows)]
                                    x_clean = [x for x in x_axis if x is not None]

                                    if not x_clean:
                                        log(app, f"[PV] No x-axis values readable in '{child.loc_name}'")
                                        continue

                                    x_max = max(x_clean)

                                    # Decide what x-axis is and fix units:
                                    # - If it’s huge (e.g., 140000..325000), it’s almost certainly kW → convert to MW.
                                    # - If it’s ~0..1 (or small), keep it as Loading_pu (still export it).
                                    is_power_like = x_max > 2.5  # heuristic: loading rarely > ~2.0
                                    power_mw = [None] * n_rows
                                    loading_pu = [None] * n_rows

                                    if is_power_like:
                                        # Unit fix: kW -> MW if values are large
                                        scale = 1.0
                                        if x_max > 20000:   # typical kW magnitude for MV networks
                                            scale = 1.0 / 1000.0

                                        power_mw = [(x * scale) if x is not None else None for x in x_axis]

                                        # Also export a normalized Loading_pu (0..1) from the power axis (no hardcode)
                                        p_vals = [p for p in power_mw if p is not None]
                                        pmin, pmax = min(p_vals), max(p_vals)
                                        denom = (pmax - pmin) if (pmax - pmin) != 0 else 1.0
                                        loading_pu = [((p - pmin) / denom) if p is not None else None for p in power_mw]
                                    else:
                                        # Treat x as Loading_pu
                                        loading_pu = x_axis

                                    # Export a curve for EACH bus that has a voltage column
                                    for bus in bus_terms:
                                        vol_col = _find_voltage_col(app, child, bus)
                                        if vol_col is None:
                                            continue

                                        bus_name = getattr(bus, "loc_name", "Bus?").strip()
                                        cont_name = clean_label(child.loc_name).strip()

                                        for r in range(n_rows):
                                            v_pu = _elmres_get(child, r, vol_col)
                                            if v_pu is None:
                                                continue

                                            # Normalize contingency from the child name (strips any "Bus x" if PF puts it there)
                                            _, cont_name = parse_bus_contingency(child.loc_name)

                                            row = {
                                                #"Scenario": bus_name,         # <- clean: Scenario is just Bus for GUI
                                                "Bus": bus_name,
                                                "Contingency": cont_name,
                                                "Step": r,                     # <- important for sorting
                                            }
                                            if power_mw[r] is not None:
                                                row["Power_MW"] = power_mw[r]
                                            if loading_pu[r] is not None:
                                                row["Loading_pu"] = loading_pu[r]
                                            row["Voltage_pu"] = v_pu

                                            all_pv_data.append(row)

                                write_dicts(os.path.join(out_dir, "pv_results.csv"), all_pv_data)
                                log(app, f"Saved pv_results.csv ({len(all_pv_data)} rows)")
                        else:
                            log(app, "Warning: No result file found from PV command")

                            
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

                            bus_name, cont_name = parse_bus_contingency(child.loc_name)
                            if bus_name in gen_bus_names:
                                continue

                            for r in range(n_rows):
                                v_pu = _elmres_get(child, r, None)   # x-axis
                                q_mv = _elmres_get(child, r, 0)      # only curve column
                                if v_pu is None or q_mv is None:
                                    continue

                                all_qv_data.append({
                                    "Bus": bus_name,
                                    "Contingency": cont_name,
                                    "Step": r,
                                    "Q_Mvar": q_mv,
                                    "Voltage_pu": v_pu,
                                })







                        log(app, f"[QV] Total exported rows: {len(all_qv_data)}")
                        write_dicts(os.path.join(out_dir, "qv_results.csv"), all_qv_data)
                        log(app, f"Saved qv_results.csv ({len(all_qv_data)} rows)")



                    # Export QV plot
                    qv_plot_path = os.path.join(out_dir, "qv_plot.png")
                    if not export_pf_plot_as_image(app, qv_plot_path, "QV"):
                        plot = create_and_show_plot(app, qv_res, "qv")
                        export_pf_plot_as_image(app, qv_plot_path, "QV")
        # 7) Metrics: VSM from PV, VQVI from QV
        # -------------------- VSM / VQVI (after PV+QV CSVs exist) --------------------
        pv_csv = out_path / "pv_results.csv"
        qv_csv = out_path / "qv_results.csv"

        # VSM (needs pv_results.csv)
        if pv_csv.exists():
            try:
                vsm_df = compute_vsm_from_pv_csv(pv_csv, p0_mw=p0_mw)
                vsm_df.to_csv(out_path / "vsm_results.csv", index=False)
                log(app, f"Saved vsm_results.csv ({len(vsm_df)} rows)")
            except Exception as e:
                log(app, f"[VSM] Failed: {type(e).__name__}: {e}")
        else:
            log(app, f"[VSM] Skipped: missing {pv_csv}")

        # VQVI (needs qv_results.csv)
        if qv_csv.exists():
            try:
                vqvi_df = compute_vqvi_from_qv_csv(qv_csv)
                log(app, f"[VQVI] Columns: {list(vqvi_df.columns)}")
                df = pd.read_csv(qv_csv)
                print(df.columns)
                print(df["Contingency"].value_counts().head(20))

                vqvi_df.to_csv(out_path / "vqvi_results.csv", index=False)
                log(app, f"Saved vqvi_results.csv ({len(vqvi_df)} rows)")
            except Exception as e:
                log(app, f"[VQVI] Failed: {type(e).__name__}: {e}")
        else:
            log(app, f"[VQVI] Skipped: missing {qv_csv}")
            
        conts = build_contingencies(
            app,
            include_lines=True,
            include_trafos=False,
            include_gens=True,
            include_shunts=False
        )
        log(app, f"[VQVI] Built {len(conts)} contingencies (lines+trafos)")
        
        # ---------------------------------------- ALL contingencies ----------------------------------------
        
        # -------------------- VSM for ALL contingencies --------------------
        try:
            vsm_all_df, pv_all_df = run_vsm_all_contingencies(
                app=app,
                ldf=ldf,
                pv_cmd=pv_cmd,
                contingencies=conts,
                get_result_file_from_cmd=get_result_file_from_cmd,
                save_network_state_fn=save_network_state,
                restore_network_state_fn=restore_network_state,
                log_fn=log,
                p0_mw=p0_mw,
                list_res_vars_fn=list_res_vars,
                export_pv_curves=True,
            )

            # PV points (all contingencies)
            pv_all_path = out_path / "pv_results_all_contingencies.csv"
            pv_all_df.to_csv(pv_all_path, index=False)
            log(app, f"Saved pv_results_all_contingencies.csv ({len(pv_all_df)} rows)")

            # Ensure VSM types then sort globally by VSM (worst first)
            if not vsm_all_df.empty:
                if "Contingency" in vsm_all_df.columns:
                    vsm_all_df["Contingency"] = vsm_all_df["Contingency"].astype(str).str.strip()
                if "Bus" in vsm_all_df.columns:
                    vsm_all_df["Bus"] = vsm_all_df["Bus"].astype(str).str.strip()
                if "VSM_abs_P" in vsm_all_df.columns:
                    vsm_all_df["VSM_abs_P"] = pd.to_numeric(vsm_all_df["VSM_abs_P"], errors="coerce")

                vsm_all_df = vsm_all_df.sort_values(["VSM_abs_P", "Contingency", "Bus"], ascending=[True, True, True])

            # Postprocess writes ONLY vsm_all_contingencies.csv + worst files (no *_sorted.csv)
            ppvsm = postprocess_vsm_all(out_dir, vsm_df=vsm_all_df)

            log(app, f"Saved: {ppvsm['sorted'].name}")               # now vsm_all_contingencies.csv
            log(app, f"Saved: {ppvsm['worst_per_bus'].name}")
            log(app, f"Saved: {ppvsm['worst_per_contingency'].name}")

        except Exception as e:
            log(app, f"[VSM-ALL] Failed: {type(e).__name__}: {e}")




        # -------------------- QV + VQVI for ALL contingencies --------------------
        try:
            # Make sure QV command is configured (important if base QV was disabled)
            configure_command_for_plot_output(app, qv_cmd, "QV Command (ALL)")

            qv_all_df = run_qv_all_contingencies(
                app=app,
                ldf=ldf,
                qv_cmd=qv_cmd,
                contingencies=conts,
                get_result_file_from_cmd=get_result_file_from_cmd,
                save_network_state_fn=save_network_state,
                restore_network_state_fn=restore_network_state,
                log_fn=log,
                include_base_case=True,   # ensures Base Case rows exist
            )

            qv_all_path = out_path / "qv_results_all_contingencies.csv"
            qv_all_df.to_csv(qv_all_path, index=False)
            log(app, f"Saved qv_results_all_contingencies.csv ({len(qv_all_df)} rows)")

            # Compute VQVI from the ALL-QV file (consistent pipeline)
            vqvi_all_df = compute_vqvi_from_qv_csv(qv_all_path)

            # Always sort by Contingency (then worst first)
            if not vqvi_all_df.empty:
                if "Contingency" in vqvi_all_df.columns:
                    vqvi_all_df["Contingency"] = vqvi_all_df["Contingency"].astype(str).str.strip()
                if "Bus" in vqvi_all_df.columns:
                    vqvi_all_df["Bus"] = vqvi_all_df["Bus"].astype(str).str.strip()
                if "VQVI" in vqvi_all_df.columns:
                    vqvi_all_df["VQVI"] = pd.to_numeric(vqvi_all_df["VQVI"], errors="coerce")
                vqvi_all_df = vqvi_all_df.sort_values(
                    ["Contingency", "VQVI", "Bus"],
                    ascending=[True, True, True]
                )

            vqvi_all_path = out_path / "vqvi_all_contingencies.csv"
            vqvi_all_df.to_csv(vqvi_all_path, index=False)
            log(app, f"Saved vqvi_all_contingencies.csv ({len(vqvi_all_df)} rows)")

            # ---- VQVI base (consistent): extract Base Case rows from ALL ----
            if "Contingency" in vqvi_all_df.columns:
                base_vqvi = vqvi_all_df[vqvi_all_df["Contingency"].astype(str).str.strip() == "Base Case"].copy()
                if not base_vqvi.empty:
                    base_vqvi.to_csv(out_path / "vqvi_results.csv", index=False)
                    log(app, f"Saved vqvi_results.csv (Base Case) ({len(base_vqvi)} rows)")

            # ---- worst outputs (NO extra *_sorted.csv) ----
            # Worst contingency per Bus (min VQVI)
            if not vqvi_all_df.empty and {"Bus", "VQVI"}.issubset(vqvi_all_df.columns):
                d = vqvi_all_df.dropna(subset=["VQVI"]).copy()
                if not d.empty:
                    idx = d.groupby("Bus")["VQVI"].idxmin()
                    worst_per_bus = d.loc[idx].sort_values(["Bus", "VQVI"], ascending=[True, True])
                    worst_per_bus.to_csv(out_path / "vqvi_worst_per_bus.csv", index=False)
                    log(app, f"Saved vqvi_worst_per_bus.csv ({len(worst_per_bus)} rows)")

            # Worst Bus per Contingency (min VQVI)
            if not vqvi_all_df.empty and {"Contingency", "VQVI"}.issubset(vqvi_all_df.columns):
                d = vqvi_all_df.dropna(subset=["VQVI"]).copy()
                if not d.empty:
                    idx = d.groupby("Contingency")["VQVI"].idxmin()
                    worst_per_cont = d.loc[idx].sort_values(["Contingency", "VQVI"], ascending=[True, True])
                    worst_per_cont.to_csv(out_path / "vqvi_worst_per_contingency.csv", index=False)
                    log(app, f"Saved vqvi_worst_per_contingency.csv ({len(worst_per_cont)} rows)")

        except Exception as e:
            log(app, f"[QV/VQVI-ALL] Failed: {type(e).__name__}: {e}")

            
        # -------------------- Line Indices for ALL contingencies --------------------
        
        li_df = run_line_indices_all_contingencies(
            app=app,
            ldf=ldf,
            contingencies=conts,
            save_network_state_fn=save_network_state,
            restore_network_state_fn=restore_network_state,
            log_fn=log,
        )

        li_df.to_csv(out_path / "line_indices_all_contingencies.csv", index=False)
        log(app, f"Saved line_indices_all_contingencies.csv ({len(li_df)} rows)")
        
        li_path = out_path / "line_indices_all_contingencies.csv"
        # Sort line_indices_all_contingencies.csv in-place by Contingency (then RiskScore desc)
        if not li_df.empty:
            li_df = li_df.copy()
            if "Contingency" in li_df.columns:
                li_df["Contingency"] = li_df["Contingency"].astype(str).str.strip()

            # Ensure there is a RiskScore
            idx_cols = [c for c in ["FVSI", "LQP", "NLSI"] if c in li_df.columns]
            for c in idx_cols:
                li_df[c] = pd.to_numeric(li_df[c], errors="coerce")
            if "RiskScore" not in li_df.columns:
                li_df["RiskScore"] = li_df[idx_cols].max(axis=1, skipna=True) if idx_cols else pd.NA
            else:
                li_df["RiskScore"] = pd.to_numeric(li_df["RiskScore"], errors="coerce")

            # Normalize line name column for worst-per-line export
            if "line" not in li_df.columns:
                for cand in ["line_name", "Line", "LineName", "Name"]:
                    if cand in li_df.columns:
                        li_df["line"] = li_df[cand].astype(str).str.strip()
                        break

            li_df = sort_line_indices_by_contingency_then_line(li_df)
            li_df.to_csv(out_path / "line_indices_all_contingencies.csv", index=False)

            # Worst per contingency (max RiskScore)
            if {"Contingency", "RiskScore"}.issubset(li_df.columns):
                d = li_df.dropna(subset=["RiskScore"]).copy()
                if not d.empty:
                    idx = d.groupby("Contingency")["RiskScore"].idxmax()
                    worst_c = d.loc[idx].sort_values(["Contingency", "RiskScore"], ascending=[True, False])
                    worst_c.to_csv(out_path / "line_indices_worst_per_contingency.csv", index=False)

            # Worst per line (max RiskScore)
            if {"line", "RiskScore"}.issubset(li_df.columns):
                d = li_df.dropna(subset=["RiskScore"]).copy()
                if not d.empty:
                    idx = d.groupby("line")["RiskScore"].idxmax()
                    worst_l = d.loc[idx].sort_values(["RiskScore"], ascending=[False])
                    worst_l.to_csv(out_path / "line_indices_worst_per_line.csv", index=False)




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
