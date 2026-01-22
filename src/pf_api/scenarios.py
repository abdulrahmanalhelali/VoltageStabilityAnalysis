def get_scen_folder(app):
    return app.GetProjectFolder("scen")

def create_scenario(app, name, parent_folder=None):
    folder = parent_folder if parent_folder else get_scen_folder(app)
    scen = folder.CreateObject("IntScenario", name)
    return scen

def activate_scenario(scen):
    scen.Activate()

def deactivate_scenario(scen):
    try:
        scen.Deactivate()
    except Exception:
        pass

def delete_scenario(scen):
    try:
        scen.Delete()
    except Exception:
        pass
