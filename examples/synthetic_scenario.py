#!/usr/bin/env python3
"""Local synthetic walk-through of the federated logout coordinator.

Run from the workspace root::

    python3 examples/synthetic_scenario.py

The script uses only the standard library and in-memory synthetic data; it
performs no network access.  It mirrors tests/test_end_to_end_scenario.py
and prints the coordinator's decisions and the exact "still waiting" report.
"""

from __future__ import annotations

import os
import sys

# Allow running directly from a checkout without installing the package.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from federated_logout import (  # noqa: E402
    ChannelKind,
    LoginParticipation,
    LeafParticipation,
    LogoutCoordinator,
    ManualClock,
    Receipt,
    ReceiptKind,
    SystemChannelPolicy,
)


def line(title: str) -> None:
    print(f"\n=== {title} ===")


def show_waiting(coord: LogoutCoordinator, campaign_id: str) -> None:
    items = coord.waiting(campaign_id)
    if not items:
        print(f"  waiting[{campaign_id}] = <empty: campaign complete>")
        return
    for w in items:
        proxy = f" via={w.via_proxy}" if w.via_proxy else ""
        delivered = " delivered" if w.notification_delivered else ""
        retry = " retryable" if w.retryable else (
            " exhausted" if w.retries_exhausted else ""
        )
        print(
            f"  - hop={w.hop_id} state={w.state.value}{proxy}"
            f" awaiting={w.awaiting.value} attempt={w.attempt}/{w.max_attempts}"
            f"{delivered}{retry}"
        )


def main() -> int:
    clock = ManualClock(0.0)
    coord = LogoutCoordinator(clock=clock)

    # --- Input 1+2: login-confirmed participation and accepted channels ---
    login_1 = LoginParticipation(
        sso_session_id="sso-u7-01",
        user_id="u-7",
        opened_at=0.0,
        leaves=[
            LeafParticipation("sess-crm-0001", "crm"),
            LeafParticipation("sess-hr-0001", "hr"),
            LeafParticipation("sess-wiki-0001", "wiki"),
        ],
    )
    login_2 = LoginParticipation(
        sso_session_id="sso-u7-02",
        user_id="u-7",
        opened_at=50.0,
        leaves=[LeafParticipation("sess-crm-0002", "crm")],
    )
    policies = [
        SystemChannelPolicy("crm", [ChannelKind.DIRECT_BACKCHANNEL], timeout_seconds=30),
        SystemChannelPolicy(
            "hr",
            [ChannelKind.PROXY_BACKCHANNEL],
            upstream_proxies=("proxy-hr-east", "proxy-hr-west"),
            timeout_seconds=10,
            max_retries=2,
        ),
        SystemChannelPolicy(
            "wiki",
            [ChannelKind.FRONTCHANNEL_BROWSER],
            timeout_seconds=10,
            max_retries=2,
        ),
    ]
    coord.start(login_1, policies)
    coord.start(login_2, policies)

    line("t=0 dispatch SSO login 1 (4 hops)")
    dispatches = coord.dispatch_pending("sso-u7-01")
    for d in dispatches:
        print(f"  dispatch {d.dispatch_id} channel={d.channel.value} "
              f"deadline={d.deadline_at} ref={d.notification_ref}")
    show_waiting(coord, "sso-u7-01")

    def apply(rid, sso, leaf, kind, at, **kw):
        clock.set(float(at))
        result = coord.apply_receipt(
            Receipt(
                receipt_id=rid,
                sso_session_id=sso,
                leaf_session_id=leaf,
                kind=kind,
                received_at=float(at),
                user_id="u-7",
                **kw,
            )
        )
        print(f"  receipt {rid:16s} -> {result.outcome.value}")
        return result

    line("t=2 CRM complete direct receipt settles sess-crm-0001")
    apply("crm-ok-1", "sso-u7-01", "sess-crm-0001",
          ReceiptKind.COMPLETE_RECEIPT, 2, hop_id="sess-crm-0001:direct_backchannel")

    line("t=3 Wiki background sign-off on the foreground branch")
    apply("wiki-bg-ack", "sso-u7-01", "sess-wiki-0001",
          ReceiptKind.DELIVERY_ACK, 3,
          hop_id="sess-wiki-0001:frontchannel_browser")
    show_waiting(coord, "sso-u7-01")

    line("t=4 HR complete receipt via proxy-hr-east (of two proxies)")
    apply("hr-east-ok", "sso-u7-01", "sess-hr-0001",
          ReceiptKind.COMPLETE_RECEIPT, 4, via_proxy="proxy-hr-east")
    show_waiting(coord, "sso-u7-01")

    line("t=6 duplicate CRM receipt (same receipt id)")
    apply("crm-ok-1", "sso-u7-01", "sess-crm-0001",
          ReceiptKind.COMPLETE_RECEIPT, 2,
          hop_id="sess-crm-0001:direct_backchannel")

    line("t=8 cross-login mix-up: SSO-2 campaign with SSO-1 leaf id")
    apply("cross-mix-1", "sso-u7-02", "sess-crm-0001",
          ReceiptKind.COMPLETE_RECEIPT, 8,
          hop_id="sess-crm-0001:direct_backchannel")
    print("  SSO-2 waiting (still its own PENDING session):")
    show_waiting(coord, "sso-u7-02")

    line("t=10 deadline sweep on SSO login 1")
    clock.set(10.0)
    timeout = coord.advance("sso-u7-01")
    for w in timeout.newly_timed_out:
        print(f"  newly timed out: {w.hop_id} awaiting={w.awaiting.value}")
    print("  waiting report after sweep:")
    show_waiting(coord, "sso-u7-01")

    line("t=10 retry missing hops")
    retry = coord.retry_missing("sso-u7-01")
    for d in retry.dispatches:
        print(f"  retry dispatch {d.dispatch_id} deadline={d.deadline_at}")
    for w in retry.exhausted:
        print(f"  exhausted without retry: {w.hop_id}")

    line("t=12 second background ack on retried Wiki hop (still weak)")
    apply("wiki-bg-ack-2", "sso-u7-01", "sess-wiki-0001",
          ReceiptKind.DELIVERY_ACK, 12,
          hop_id="sess-wiki-0001:frontchannel_browser")

    line("t=15 browser foreground confirmation for Wiki")
    apply("wiki-fg-ok", "sso-u7-01", "sess-wiki-0001",
          ReceiptKind.FOREGROUND_CONFIRM, 15,
          hop_id="sess-wiki-0001:frontchannel_browser")
    report_1 = coord.report("sso-u7-01")
    print(f"  SSO-1 complete={report_1.is_complete} "
          f"settled_leaves={report_1.settled_leaf_ids}")

    line("t=16 late complete receipt via the second HR proxy")
    apply("hr-west-ok-late", "sso-u7-01", "sess-hr-0001",
          ReceiptKind.COMPLETE_RECEIPT, 16, via_proxy="proxy-hr-west")

    line("t=20 dispatch SSO login 2 (same user, another login)")
    clock.set(20.0)
    for d in coord.dispatch_pending("sso-u7-02"):
        print(f"  dispatch {d.dispatch_id} deadline={d.deadline_at}")

    line("t=21 correct receipt for SSO-2's own CRM leaf")
    apply("crm-ok-2", "sso-u7-02", "sess-crm-0002",
          ReceiptKind.COMPLETE_RECEIPT, 21,
          hop_id="sess-crm-0002:direct_backchannel")
    report_2 = coord.report("sso-u7-02")
    print(f"  SSO-2 complete={report_2.is_complete} "
          f"settled_leaves={report_2.settled_leaf_ids}")

    line("final state")
    print(f"  campaigns: {coord.list_campaign_ids()}")
    print(f"  SSO-1 complete={coord.report('sso-u7-01').is_complete}")
    print(f"  SSO-2 complete={coord.report('sso-u7-02').is_complete}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
