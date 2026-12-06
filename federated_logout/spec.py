"""Resolve the three stated inputs into a concrete logout specification."""

from __future__ import annotations

from collections.abc import Sequence

from .enums import ChannelKind
from .errors import ConfigurationError
from .model import (
    LoginParticipation,
    LogoutSpec,
    ParticipantSpec,
    RouteSpec,
    SystemChannelPolicy,
)


def build_logout_spec(
    participation: LoginParticipation,
    policies: Sequence[SystemChannelPolicy],
) -> LogoutSpec:
    """Combine login-confirmed participation with per-system channel policies.

    Resolution rules (the defensive core of the topology):

    * Every participating leaf must have a policy for its ``system_id``.
    * Leaf session ids must be unique inside one SSO login -- each actual
      session is settled independently.
    * A ``PROXY_BACKCHANNEL`` policy is expanded once per configured
      upstream proxy, so the same leaf may have two independent proxy hops.
      A proxy channel without any proxy id is a configuration error.
    * A ``FRONTCHANNEL_BROWSER`` route requires foreground confirmation;
      direct/proxy back-channel routes require a complete receipt.
    """

    if not participation.sso_session_id or not participation.user_id:
        raise ConfigurationError(
            "LoginParticipation requires non-empty sso_session_id and user_id"
        )

    policy_by_system: dict[str, SystemChannelPolicy] = {}
    for policy in policies:
        if not policy.system_id:
            raise ConfigurationError("SystemChannelPolicy has empty system_id")
        if policy.system_id in policy_by_system:
            raise ConfigurationError(
                f"duplicate channel policy for system {policy.system_id!r}"
            )
        if not policy.accepted_channels:
            raise ConfigurationError(
                f"system {policy.system_id!r} accepts no notification channels"
            )
        policy_by_system[policy.system_id] = policy

    participants: list[ParticipantSpec] = []
    seen_leaves: set[str] = set()
    seen_hop_ids: set[str] = set()

    for leaf in participation.leaves:
        if not leaf.leaf_session_id or not leaf.system_id:
            raise ConfigurationError(
                f"invalid leaf participation: {leaf!r}"
            )
        if leaf.leaf_session_id in seen_leaves:
            raise ConfigurationError(
                f"duplicate leaf_session_id {leaf.leaf_session_id!r} in one "
                "SSO login; each actual session must be modelled once"
            )
        seen_leaves.add(leaf.leaf_session_id)

        policy = policy_by_system.get(leaf.system_id)
        if policy is None:
            raise ConfigurationError(
                f"no SystemChannelPolicy for system {leaf.system_id!r} "
                f"(leaf {leaf.leaf_session_id!r}); accepted channels are an "
                "explicit input and cannot be guessed"
            )

        routes: list[RouteSpec] = []
        for raw_channel in policy.accepted_channels:
            channel = ChannelKind(raw_channel)
            if channel is ChannelKind.PROXY_BACKCHANNEL:
                if not policy.upstream_proxies:
                    raise ConfigurationError(
                        f"system {leaf.system_id!r} accepts proxy backchannel "
                        f"but declares no upstream_proxies"
                    )
                for proxy_id in policy.upstream_proxies:
                    route = RouteSpec.create(
                        leaf_session_id=leaf.leaf_session_id,
                        system_id=leaf.system_id,
                        channel=channel,
                        via_proxy=proxy_id,
                        timeout_seconds=policy.timeout_seconds,
                        max_retries=policy.max_retries,
                    )
                    routes.append(route)
            else:
                routes.append(
                    RouteSpec.create(
                        leaf_session_id=leaf.leaf_session_id,
                        system_id=leaf.system_id,
                        channel=channel,
                        timeout_seconds=policy.timeout_seconds,
                        max_retries=policy.max_retries,
                    )
                )

        for route in routes:
            if route.hop_id in seen_hop_ids:
                raise ConfigurationError(
                    f"duplicate hop_id {route.hop_id!r} in campaign "
                    f"{participation.sso_session_id!r}"
                )
            seen_hop_ids.add(route.hop_id)

        participants.append(
            ParticipantSpec(
                leaf_session_id=leaf.leaf_session_id,
                system_id=leaf.system_id,
                routes=tuple(routes),
            )
        )

    return LogoutSpec(
        sso_session_id=participation.sso_session_id,
        user_id=participation.user_id,
        opened_at=participation.opened_at,
        participants=tuple(participants),
    )


def validate_spec(spec: LogoutSpec) -> None:
    """Validate a hand-built :class:`LogoutSpec` (used by ``start_spec``)."""

    if not spec.sso_session_id or not spec.user_id:
        raise ConfigurationError("LogoutSpec requires sso_session_id and user_id")
    seen_leaves: set[str] = set()
    seen_hops: set[str] = set()
    for participant in spec.participants:
        if participant.leaf_session_id in seen_leaves:
            raise ConfigurationError(
                f"duplicate leaf_session_id {participant.leaf_session_id!r}"
            )
        seen_leaves.add(participant.leaf_session_id)
        if not participant.routes:
            raise ConfigurationError(
                f"leaf {participant.leaf_session_id!r} has no routes"
            )
        for route in participant.routes:
            if route.hop_id in seen_hops:
                raise ConfigurationError(f"duplicate hop_id {route.hop_id!r}")
            seen_hops.add(route.hop_id)
            if route.leaf_session_id != participant.leaf_session_id:
                raise ConfigurationError(
                    f"route {route.hop_id!r} leaf mismatch: "
                    f"{route.leaf_session_id!r} != {participant.leaf_session_id!r}"
                )
            if route.system_id != participant.system_id:
                raise ConfigurationError(
                    f"route {route.hop_id!r} system mismatch"
                )
            if route.channel is ChannelKind.PROXY_BACKCHANNEL and not route.via_proxy:
                raise ConfigurationError(
                    f"proxy route {route.hop_id!r} has no via_proxy"
                )
