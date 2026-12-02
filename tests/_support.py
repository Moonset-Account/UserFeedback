"""Shared test helpers (not a test module: name starts with an underscore)."""

from fractions import Fraction

import adapter_packager as ap


def mat(*rows):
    """Build an exact rational matrix from ints / fraction strings."""

    return [[Fraction(str(v)) for v in row] for row in rows]


def serve_equals_reference(bundle, layers, layer_name, inputs):
    """Assert served output equals the stacked per-adapter reference output."""

    loaded = ap.load_bundle(bundle)
    served = loaded.serve(layer_name, inputs).matrix()
    reference = ap.reference_output(layers, layer_name, inputs)
    assert served == reference, f"served {served} != reference {reference}"
    return served


def all_layers_equal(bundle, layers, inputs):
    """Assert every layer in the bundle serves exactly its reference output."""

    loaded = ap.load_bundle(bundle)
    for name in loaded.layer_names:
        served = loaded.serve(name, inputs).matrix()
        reference = ap.reference_output(layers, name, inputs)
        assert served == reference, f"layer {name}: {served} != {reference}"
