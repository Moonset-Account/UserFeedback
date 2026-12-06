"""Exceptions raised by the federated logout coordinator.

Receipt problems (unknown correlation ids, invalid payloads, ...) are
*not* raised: they are reported through :class:`ReceiptResult` so that an
interleaved stream of events can be processed one-by-one.  Only local
configuration / programming errors raise.
"""

from __future__ import annotations


class FederatedLogoutError(Exception):
    """Base class for all coordinator errors."""


class ConfigurationError(FederatedLogoutError):
    """The participation graph or channel policy is internally invalid."""


class UnknownCampaignError(FederatedLogoutError):
    """A campaign id was used that the coordinator never started."""
