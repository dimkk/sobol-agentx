from .server import build_app as demo


def build_app():
    app = demo(sandbox=True)
    app.default_caller = app.policy.resolve_caller({"subject":"sandbox","roles":["editor"]})
    return app
