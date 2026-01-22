def get_study_cases(app):
    return app.GetProjectFolder("study").GetContents()

def find_study_case_by_name(app, name):
    for sc in get_study_cases(app):
        if sc.loc_name == name:
            return sc
    return None
