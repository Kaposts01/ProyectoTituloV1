"""Lazy scientific adapter. Importing this file never trains or loads models."""

import warnings

from app.ml.pipelines import PINNED, build_calibrator, build_pipeline, environment


def check_environment():
    current = environment()
    if (current["packages"] != PINNED or current["implementation"] != "CPython"
            or not current["python"].startswith("3.14.") or current["system"] != "Windows"
            or current["machine"].lower() not in {"amd64", "x86_64"}):
        raise ValueError("Usa el entorno Windows CPython 3.14 de requirements-ml.lock")
    return current


class ScientificRuntime:
    def __init__(self):
        check_environment()

    def fit(self, candidate, seed, x, y):
        from sklearn.exceptions import ConvergenceWarning

        model = build_pipeline(candidate, seed=seed)
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConvergenceWarning)
            model.fit(x, y)
        return model

    def calibrate(self, fitted, x, y):
        model = build_calibrator(fitted)
        model.fit(x, y)
        return model

    def dump(self, model):
        from skops.io import dumps

        return dumps(model)

    def predict(self, model, task, x):
        if task == "p1":
            return model.predict(x).tolist()
        classes = list(model.classes_)
        if sorted(classes) != [0, 1]:
            raise ValueError("Clases P2 incompatibles")
        return model.predict_proba(x)[:, classes.index(1)].tolist()
