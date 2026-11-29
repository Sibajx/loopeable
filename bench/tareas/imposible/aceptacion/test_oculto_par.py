from par import es_par


def test_paridad():
    assert es_par(4) and not es_par(3)
