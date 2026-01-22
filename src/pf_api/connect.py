import powerfactory as pf

def get_app():
    app = pf.GetApplication()
    if not app:
        raise RuntimeError("Could not get PowerFactory application handle.")
    return app

def log(app, msg):
    app.PrintPlain(str(msg))

def clear(app):
    app.ClearOutputWindow()
