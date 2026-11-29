from precio import total


def test_con_descuento():
    assert total([10, 20], descuento=0.1) == 27


def test_sin_descuento():
    assert total([5]) == 5
