"""Tapa los tokens con forma conocida en textos que se guardan o se muestran (eventos, comandos, salidas).

Anthropic, GitHub, Slack, bot de Telegram y `Bearer …`: queda el prefijo (grupo 1) seguido de `[REDACTADO]`, para
saber qué se tapó sin guardar el secreto. skills/loopeable/stop_hook.py va suelto y lleva una copia de PATRONES; una
prueba exige que sean iguales.
"""
import re

PATRONES = [re.compile(p, f) for p, f in (
    (r"(sk-ant-)[A-Za-z0-9_-]{8,}", 0),
    (r"\b(gh[pousr]_)[A-Za-z0-9]{20,}", 0),
    (r"\b(github_pat_)[A-Za-z0-9_]{20,}", 0),
    (r"\b(xox[bp]-)[A-Za-z0-9-]{10,}", 0),
    (r"\b(bot\d+:)[A-Za-z0-9_-]{20,}", 0),
    (r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.I),
)]


def redactar(texto: str) -> str:
    for patron in PATRONES:
        texto = patron.sub(r"\1[REDACTADO]", texto)
    return texto
