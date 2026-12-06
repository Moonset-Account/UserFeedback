"""Tests for resolving the three stated inputs into a route specification."""

import unittest

from federated_logout import (
    ChannelKind,
    ConfigurationError,
    ConfirmationKind,
    LeafParticipation,
    LoginParticipation,
    LogoutCoordinator,
    ManualClock,
    RouteSpec,
    SystemChannelPolicy,
    build_logout_spec,
)


def participation():
    return LoginParticipation(
        sso_session_id="sso-1",
        user_id="u-1",
        opened_at=0.0,
        leaves=[
            LeafParticipation("leaf-crm", "crm"),
            LeafParticipation("leaf-hr", "hr"),
            LeafParticipation("leaf-wiki", "wiki"),
        ],
    )


def policies():
    return [
        SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL], timeout_seconds=10),
        SystemChannelPolicy(
            "hr",
            [ChannelKind.PROXY_BACKCHANNEL],
            upstream_proxies=("proxy-hr",),
            timeout_seconds=10,
            max_retries=1,
        ),
        SystemChannelPolicy("wiki", [ChannelKind.FRONTCHANNEL_BROWSER], timeout_seconds=5),
    ]


class SpecResolutionTests(unittest.TestCase):
    def test_three_channel_kinds_resolve_to_expected_hops(self):
        spec = build_logout_spec(participation(), policies())
        hops = {route.hop_id: route for route in spec.routes()}

        self.assertEqual(
            set(hops),
            {
                "leaf-crm:direct_backchannel",
                "leaf-hr:proxy_backchannel:proxy-hr",
                "leaf-wiki:frontchannel_browser",
            },
        )

        crm = hops["leaf-crm:direct_backchannel"]
        self.assertIs(crm.channel, ChannelKind.DIRECT_BACKCHANNEL)
        self.assertIs(crm.requirement, ConfirmationKind.COMPLETE_RECEIPT)
        self.assertIsNone(crm.via_proxy)
        self.assertEqual(crm.max_attempts, 3)  # max_retries default 2

        hr = hops["leaf-hr:proxy_backchannel:proxy-hr"]
        self.assertIs(hr.channel, ChannelKind.PROXY_BACKCHANNEL)
        self.assertEqual(hr.via_proxy, "proxy-hr")
        self.assertIs(hr.requirement, ConfirmationKind.COMPLETE_RECEIPT)
        self.assertEqual(hr.max_attempts, 2)  # policy max_retries=1

        wiki = hops["leaf-wiki:frontchannel_browser"]
        self.assertIs(wiki.channel, ChannelKind.FRONTCHANNEL_BROWSER)
        self.assertIs(wiki.requirement, ConfirmationKind.FOREGROUND_CONFIRMATION)
        self.assertEqual(wiki.timeout_seconds, 5.0)

    def test_dual_proxy_topology_creates_two_distinct_hops(self):
        p = LoginParticipation(
            sso_session_id="sso-dual",
            user_id="u-1",
            leaves=[LeafParticipation("leaf-hr", "hr")],
        )
        pol = [
            SystemChannelPolicy(
                "hr",
                [ChannelKind.PROXY_BACKCHANNEL],
                upstream_proxies=("proxy-east", "proxy-west"),
            )
        ]
        spec = build_logout_spec(p, pol)
        hop_ids = [r.hop_id for r in spec.routes()]
        self.assertEqual(
            hop_ids,
            [
                "leaf-hr:proxy_backchannel:proxy-east",
                "leaf-hr:proxy_backchannel:proxy-west",
            ],
        )
        proxies = {r.via_proxy for r in spec.routes()}
        self.assertEqual(proxies, {"proxy-east", "proxy-west"})

    def test_mixed_channels_for_one_system(self):
        p = LoginParticipation(
            sso_session_id="sso-mix",
            user_id="u-1",
            leaves=[LeafParticipation("leaf-wiki", "wiki")],
        )
        pol = [
            SystemChannelPolicy(
                "wiki",
                [ChannelKind.FRONTCHANNEL_BROWSER, ChannelKind.DIRECT_BACKCHANNEL],
            )
        ]
        spec = build_logout_spec(p, pol)
        self.assertEqual(
            [r.channel for r in spec.routes()],
            [ChannelKind.FRONTCHANNEL_BROWSER, ChannelKind.DIRECT_BACKCHANNEL],
        )
        self.assertEqual(
            [r.requirement for r in spec.routes()],
            [
                ConfirmationKind.FOREGROUND_CONFIRMATION,
                ConfirmationKind.COMPLETE_RECEIPT,
            ],
        )

    def test_unknown_system_policy_is_configuration_error(self):
        p = LoginParticipation(
            "sso-bad", "u-1", [LeafParticipation("leaf-x", "ghost-system")]
        )
        with self.assertRaises(ConfigurationError):
            build_logout_spec(p, policies())

    def test_duplicate_leaf_session_in_one_login_rejected(self):
        p = LoginParticipation(
            "sso-dup-leaf",
            "u-1",
            [
                LeafParticipation("leaf-same", "crm"),
                LeafParticipation("leaf-same", "crm"),
            ],
        )
        pol = [SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL])]
        with self.assertRaises(ConfigurationError):
            build_logout_spec(p, pol)

    def test_proxy_channel_without_proxy_is_configuration_error(self):
        p = LoginParticipation(
            "sso-noproxy", "u-1", [LeafParticipation("leaf-hr", "hr")]
        )
        pol = [SystemChannelPolicy("hr", [ChannelKind.PROXY_BACKCHANNEL])]
        with self.assertRaises(ConfigurationError):
            build_logout_spec(p, pol)

    def test_duplicate_policy_system_rejected(self):
        with self.assertRaises(ConfigurationError):
            build_logout_spec(
                participation(),
                [
                    SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL]),
                    SystemChannelPolicy("crm", [ChannelKind.FRONTCHANNEL_BROWSER]),
                ],
            )

    def test_empty_channel_list_rejected(self):
        p = LoginParticipation(
            "sso-nochan", "u-1", [LeafParticipation("leaf-crm", "crm")]
        )
        with self.assertRaises(ConfigurationError):
            build_logout_spec(p, [SystemChannelPolicy("crm", [])])

    def test_route_spec_create_requires_proxy_for_proxy_channel(self):
        with self.assertRaises(ValueError):
            RouteSpec.create(
                leaf_session_id="l",
                system_id="hr",
                channel=ChannelKind.PROXY_BACKCHANNEL,
            )

    def test_duplicate_campaign_start_rejected(self):
        coord = LogoutCoordinator(clock=ManualClock())
        coord.start(participation(), policies())
        with self.assertRaises(ConfigurationError):
            coord.start(participation(), policies())

    def test_empty_participation_starts_complete_campaign(self):
        coord = LogoutCoordinator(clock=ManualClock())
        p = LoginParticipation("sso-empty", "u-1", [])
        report = coord.start(p, [])
        self.assertTrue(report.is_complete)
        self.assertEqual(report.total_leaves, 0)
        self.assertEqual(report.waiting, ())


if __name__ == "__main__":
    unittest.main()
