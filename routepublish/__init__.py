"""routepublish — publish a confidential park-shuttle network as a safe public map.

Public API overview
-------------------
Input model:
    Stop, Line, Segment, PermissionRule, RouteNetwork, NetworkBuilder,
    TransferTable

Engines:
    OriginalNetwork   -- authoritative shortest times on the full network
    PublishedMap      -- routing over contracted public connections
    PublicConnection, Leg, RoutePlan

Publishing / verification / privacy:
    publish_network, Publication
    verify_equivalence, VerificationReport, TicketCheck, Mismatch
    scan_for_leaks, assert_public_safe, PrivacyReport

Synthetic fixtures (offline validation):
    build_campus_network, build_loop_transfer_network,
    build_permission_network, build_ticket_network
"""

from .contraction import (
    FragmentTrace,
    PublicConnection,
    ConnectionBuilder,
    build_connections,
)
from .errors import (
    PrivacyLeakError,
    RouteDataError,
    RoutePublishError,
    VerificationError,
)
from .model import (
    Line,
    NetworkBuilder,
    PermissionRule,
    RouteNetwork,
    Segment,
    Stop,
)
from .oracle import OriginalNetwork
from .privacy import (
    Leak,
    PrivacyReport,
    assert_public_safe,
    scan_for_leaks,
    secret_tokens,
)
from .public import Leg, PublishedMap, RoutePlan
from .publisher import Publication, publish_network
from .transfer import TransferTable
from .verify import (
    Mismatch,
    TicketCheck,
    VerificationReport,
    verify_equivalence,
)
from . import synthetic

__version__ = "1.0.0"

__all__ = [
    # model
    "Stop",
    "Line",
    "Segment",
    "PermissionRule",
    "RouteNetwork",
    "NetworkBuilder",
    "TransferTable",
    # engines
    "OriginalNetwork",
    "PublishedMap",
    "PublicConnection",
    "ConnectionBuilder",
    "build_connections",
    "FragmentTrace",
    "Leg",
    "RoutePlan",
    # publishing / verification / privacy
    "Publication",
    "publish_network",
    "verify_equivalence",
    "VerificationReport",
    "TicketCheck",
    "Mismatch",
    "scan_for_leaks",
    "assert_public_safe",
    "PrivacyReport",
    "Leak",
    "secret_tokens",
    # errors
    "RoutePublishError",
    "RouteDataError",
    "VerificationError",
    "PrivacyLeakError",
    # fixtures
    "synthetic",
    "__version__",
]
