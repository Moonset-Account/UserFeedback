"""stripe_receiver — receive-end model for a striped virtual switch port.

Public API overview::

    from stripe_receiver import (
        ReceiverConfig, Receiver, run_receiver,
        Symbol, Data, Idle, Marker, Event, ChannelInput,
        Stripe, ReceiverResult, LossEvent, InvalidInterval, LockEvent,
        CompensationAction, ReceiverStats, LossReason,
        Scenario, standard_stripe_scenario, payload,
    )

The package is pure Python (3.11+) with no third-party dependencies.
"""

from .engine import DriftCompensator, Receiver, TagUnwrapper, correlate_matches, run_receiver
from .model import (
    ChannelInput,
    ChannelStripeDetail,
    CompensationAction,
    Event,
    InvalidInterval,
    LockEvent,
    LockKind,
    LossEvent,
    LossReason,
    MarkerObs,
    ReceiverConfig,
    ReceiverResult,
    ReceiverStats,
    RoundMatch,
    Stripe,
    Symbol,
    SymbolKind,
    data,
    idle,
    marker,
)
from .synth import Scenario, payload, standard_stripe_scenario, uniform_tick

__version__ = "1.0.0"

__all__ = [
    # engine
    "Receiver",
    "run_receiver",
    "DriftCompensator",
    "TagUnwrapper",
    "correlate_matches",
    # config / symbols / inputs
    "ReceiverConfig",
    "Symbol",
    "SymbolKind",
    "data",
    "idle",
    "marker",
    "Event",
    "ChannelInput",
    # results
    "ReceiverResult",
    "ReceiverStats",
    "Stripe",
    "ChannelStripeDetail",
    "RoundMatch",
    "MarkerObs",
    "LockEvent",
    "LockKind",
    "LossEvent",
    "LossReason",
    "InvalidInterval",
    "CompensationAction",
    # synthetic builders
    "Scenario",
    "standard_stripe_scenario",
    "payload",
    "uniform_tick",
    "__version__",
]
