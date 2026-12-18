from .server import build_app as demo


def build_app():
    return demo(sandbox=True)
