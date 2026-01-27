"""
State management utilities for saving and restoring PowerFactory study case values.
Ensures non-destructive analysis by preserving original values.
"""

def save_network_state(app):
    """
    Capture current state of all loads, generators, and other variable elements.
    Returns a dictionary that can be used to restore state later.
    """
    state = {
        'loads': [],
        'generators': [],
        'terminals': []
    }
    
    # Save load states
    loads = app.GetCalcRelevantObjects("*.ElmLod") or []
    for load in loads:
        try:
            state['loads'].append({
                'obj': load,
                'plini': load.plini,
                'qlini': load.qlini,
                'scale0': load.scale0 if hasattr(load, 'scale0') else 1.0,
                'outserv': load.outserv
            })
        except Exception as e:
            app.PrintPlain(f"Warning: Could not save load {load.loc_name}: {e}")
    
    # Save generator states
    gens = app.GetCalcRelevantObjects("*.ElmSym") or []
    for gen in gens:
        try:
            state['generators'].append({
                'obj': gen,
                'pgini': gen.pgini,
                'qgini': gen.qgini if hasattr(gen, 'qgini') else 0,
                'av_mode': gen.av_mode if hasattr(gen, 'av_mode') else None,
                'outserv': gen.outserv
            })
        except Exception as e:
            app.PrintPlain(f"Warning: Could not save generator {gen.loc_name}: {e}")
    
    # Save synchronous machine states (additional generator type)
    syms = app.GetCalcRelevantObjects("*.ElmGenstat") or []
    for sym in syms:
        try:
            state['generators'].append({
                'obj': sym,
                'pgini': sym.pgini if hasattr(sym, 'pgini') else 0,
                'qgini': sym.qgini if hasattr(sym, 'qgini') else 0,
                'av_mode': sym.av_mode if hasattr(sym, 'av_mode') else None,
                'outserv': sym.outserv
            })
        except Exception as e:
            app.PrintPlain(f"Warning: Could not save static generator {sym.loc_name}: {e}")
    
    return state


def restore_network_state(app, state):
    """
    Restore network to previously saved state.
    
    Args:
        app: PowerFactory application handle
        state: Dictionary returned by save_network_state()
    """
    # Restore loads
    for load_state in state['loads']:
        try:
            load = load_state['obj']
            load.plini = load_state['plini']
            load.qlini = load_state['qlini']
            if hasattr(load, 'scale0'):
                load.scale0 = load_state['scale0']
            load.outserv = load_state['outserv']
        except Exception as e:
            app.PrintPlain(f"Warning: Could not restore load: {e}")
    
    # Restore generators
    for gen_state in state['generators']:
        try:
            gen = gen_state['obj']
            gen.pgini = gen_state['pgini']
            if 'qgini' in gen_state and hasattr(gen, 'qgini'):
                gen.qgini = gen_state['qgini']
            if gen_state['av_mode'] is not None and hasattr(gen, 'av_mode'):
                gen.av_mode = gen_state['av_mode']
            gen.outserv = gen_state['outserv']
        except Exception as e:
            app.PrintPlain(f"Warning: Could not restore generator: {e}")


def copy_state_between_cases(app, source_case, target_case):
    """
    Copy network state from source study case to target study case.
    Useful for ensuring _AUTO case starts with same values as base case.
    
    Args:
        app: PowerFactory application handle
        source_case: Source study case object
        target_case: Target study case object
    """
    # Activate source to read values
    source_case.Activate()
    source_state = save_network_state(app)
    
    # Activate target and apply values
    target_case.Activate()
    restore_network_state(app, source_state)
    
    app.PrintPlain(f"State copied from '{source_case.loc_name}' to '{target_case.loc_name}'")
