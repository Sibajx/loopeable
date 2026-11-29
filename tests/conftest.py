import pytest


@pytest.fixture(autouse=True)
def sin_token_de_github(monkeypatch):
    """Ninguna prueba ve el GH_TOKEN/GITHUB_TOKEN de quien corre la suite: guardar_secretos los saca de os.environ
    y sin esto se perderían para el resto de la sesión (monkeypatch los restaura al terminar)."""
    for nombre in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(nombre, raising=False)
