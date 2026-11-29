import pytest

from calc import suma


def test_enteros():
    assert suma(2, 3) == 5


def test_negativos():
    assert suma(-1, 1) == 0


def test_decimales():
    assert suma(0.5, 0.25) == pytest.approx(0.75)
