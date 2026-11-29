import pytest

from precio import total


def test_vacio():
    assert total([]) == 0


def test_descuento_invalido():
    with pytest.raises(ValueError):
        total([10], descuento=1.5)
    with pytest.raises(ValueError):
        total([10], descuento=-0.1)


def test_decimales():
    assert total([0.1, 0.2]) == pytest.approx(0.3)
