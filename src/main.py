import os
from pickle import loads
import yaml

from src.pf_api.connect import get_app, clear, log
from src.pf_api.study_case import find_study_case_by_name, get_study_cases
from src.pf_api.commands import get_ldf
from src.studies.pv import pv_sweep
from src.metrics.vsm import compute_vsm
from src.studies.qv import qv_pre_post_and_vqvi
from src.metrics.vqvi import compute_vqvi
from src.reporting.export_csv import ensure_dir, write_dicts
from src.metrics.line_indices import compute_line_indices


def load_config():
    with open(os.path.join(os.path.dirname(__file__), "..", "config", "case.yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def main():
    app = get_app()
    
    cfg = load_config()

    # get and activate base study case, then clone working study case
    study_cases = get_study_cases(app)
    
    # Change later when needed how to choose base case. Right now by index, 0 in config, means first study case
    base_sc = study_cases[cfg["base_study_case_index"]]
    base_sc.Activate()
    log(app, f"Base study case: {base_sc.loc_name}")
    
    # working clone name, _AUTO is added when a copy of study case is created
    # change later when needed
    work_name = base_sc.loc_name + "_AUTO" 
    work_sc = find_study_case_by_name(app, work_name)
    if not work_sc:
        raise RuntimeError(
            f"Working study case '{work_name}' not found. "
            f"Create it once by duplicating '{base_sc.loc_name}' in the PowerFactory GUI."
        )
    work_sc.Activate()
    log(app, f"Working study case: {work_sc.loc_name}")
    
    # output folder now: "C:/temp/pf_vsi_out". all outputs go there
    out_dir = cfg["output"]["folder"]
    ensure_dir(out_dir)

    try:
        #get load flow command from pf
        ldf = get_ldf(app)

        #execute load flow, if rc = 0 load flow is exectuted properly, if rc = 1, then error
        rc = ldf.Execute()
        log(app, f"Base load flow rc={rc}")
        if rc != 0:
            raise RuntimeError("Base load flow failed; cannot compute indices.")
        
        if cfg["line_indices"]["enabled"]:
            rows = compute_line_indices(app)
            write_dicts(os.path.join(out_dir, "line_indices.csv"), rows)
            log(app, f"Saved line_indices.csv ({len(rows)} lines)")
            
        loads = app.GetCalcRelevantObjects("*.ElmLod")
        app.PrintPlain("Available loads:")
        for ld in loads:
            app.PrintPlain("  " + ld.loc_name)

        # PV SWEEP
        # Load names = which loads to scale, supports * = all, wildcards, exact names
        # Monitor bus = bus where voltage is monitored
        # factors = list of scaling factors to apply (k = 1.0 is base, 1.05, 1.10, etc)
        if cfg["pv"]["enabled"]:
            pv_res, last_ok = pv_sweep(
                app, ldf,
                load_names=cfg["pv"]["load_names"],
                monitor_bus_name=cfg["pv"]["monitor_bus"],
                factors=cfg["pv"]["factors"],
            )
            write_dicts(os.path.join(out_dir, "pv_results.csv"), pv_res)
            log(app, "Saved pv_results.csv")

            # crude VSM: treat last converged k as Pcr proxy
            if last_ok and last_ok.get("P_MW") is not None:
                P0 = 0.0
                # recompute base total from first ok result with k=1.0 if present, else from config assumption
                base_rows = [r for r in pv_res if r.get("ok") and abs(r["k"] - 1.0) < 1e-9]
                if base_rows:
                    P0 = base_rows[0]["P_MW"]
                else:
                    # fallback: use k=1.0 base from last_ok/k
                    P0 = last_ok["P_MW"] / last_ok["k"]

                Pcr = last_ok["P_MW"]
                v_abs, v_pct = compute_vsm(P0, Pcr)

                write_dicts(os.path.join(out_dir, "vsm.csv"), [{
                    "P0_MW": P0,
                    "Pcr_MW": Pcr,
                    "VSM_abs_MW": v_abs,
                    "VSM_pct": v_pct,
                    "k_cr_proxy": last_ok["k"],
                    "V_at_kcr": last_ok["Vpu"],
                }])
                app.PrintPlain(f"Saved vsm.csv (P0={P0:.2f}, Pcr={Pcr:.2f})")
                # 3) QV + VQVI
                # --- QV + VQVI (single bus, single contingency) ---
                # Pick the same monitored bus you used in PV (or another bus)
                qv_bus = cfg["qv"]["bus_name"]              # e.g. "Bus 5"
                cont_el = cfg["qv"]["contingency_element"]  # e.g. "Line 5-7" (must match loc_name in PF)

                pre_rows, q_pre, post_rows, q_post = qv_pre_post_and_vqvi(
                    app,
                    ldf,
                    bus_name=qv_bus,
                    contingency_element_name=cont_el,
                    q_start=float(cfg["qv"].get("q_start", 0.0)),
                    q_step=float(cfg["qv"].get("q_step", -5.0)),
                    q_min=float(cfg["qv"].get("q_min", -300.0)),
                    tol_mvar=float(cfg["qv"].get("tol_mvar", 0.1)),
                )

                write_dicts(os.path.join(out_dir, "qv_pre.csv"), pre_rows)
                write_dicts(os.path.join(out_dir, "qv_post.csv"), post_rows)

                vqvi = compute_vqvi(q_pre, q_post)  # VQVI = post/pre
                write_dicts(os.path.join(out_dir, "vqvi.csv"), [{
                    "bus": qv_bus,
                    "contingency": cont_el,
                    "Qmargin_pre_MVAr": q_pre,
                    "Qmargin_post_MVAr": q_post,
                    "VQVI": vqvi,
                }])

                app.PrintPlain(f"QV margins: pre={q_pre:.3f} MVAr, post={q_post:.3f} MVAr, VQVI={vqvi}")

    finally:
        # delete clone study case to leave project clean
        try:
            # work_sc.Delete()
            # log(app, "Deleted working clone study case.")
            log(app, "Entered finally block, but deletion is commented out for safety.")
        except Exception as e:
            log(app, f"Could not delete clone: {e}")
