def get_ldf(app):
    ldf = app.GetFromStudyCase("ComLdf")
    if not ldf:
        raise RuntimeError("ComLdf not found in active study case.")
    return ldf
# src/pf_api/commands.py
from src.pf_api.extract import by_name

def list_commands(app):
    cmds = app.GetCalcRelevantObjects("*.Com*") or []
    # Deduplicate by object reference
    uniq = []
    seen = set()
    for c in cmds:
        if id(c) in seen:
            continue
        seen.add(id(c))
        uniq.append(c)
    return uniq

def get_command_by_class(app, class_name: str):
    """
    Find the FIRST command object in the active study case whose class matches class_name,
    e.g. 'ComLdf', 'ComPvcurves', 'ComQvcurves', 'ComSimoutage'.
    """
    cmd = app.GetFromStudyCase(class_name)
    if not cmd:
        raise RuntimeError(f"Command '{class_name}' not found in active study case.")
    return cmd

def get_command_by_loc_name(app, loc_name: str):
    """
    Find command by displayed name in PowerFactory (loc_name), e.g. 'Load Flow Calculation'
    """
    cmds = list_commands(app)
    c = by_name(cmds, loc_name)
    if not c:
        raise RuntimeError(f"Command '{loc_name}' not found.")
    return c
