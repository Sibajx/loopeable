# Lo que loopeable aprendió de este repo

- Si `uv run --extra dev pytest -q` falla con la misma firma de error en dos intentos seguidos, no reintentes el mismo cambio: lee el primer fallo completo (traceback y aserción exacta) y corrige esa causa antes de tocar nada más. Los tests que tocan os.environ o _SECRETOS deben usar monkeypatch.setenv/delenv y monkeypatch.setattr con un dict nuevo, para que el estado no se filtre entre pruebas.  _(T03, 2026-11-29)_
