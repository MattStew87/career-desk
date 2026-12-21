from app import models


def test_standard_model_usage_does_not_scan_every_rate(monkeypatch):
    class Catalog(dict):
        def items(self):
            raise AssertionError('A direct rate lookup should be sufficient')

    monkeypatch.setattr(models, 'CATALOG', Catalog(models.CATALOG))
    for name, expected in dict.items(models.CATALOG):
        assert models.prices(name) == expected


def test_dated_rates_and_unknown_models():
    for name, expected in models.CATALOG.items():
        assert models.prices(name + '-2026-12-01') == expected
    assert models.prices('unknown-synthetic') is None
