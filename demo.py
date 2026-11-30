"""Demo: replay the synthetic scenarios and print the scheduling trace.

Run from the workspace root:

    python3 demo.py
"""

from mailbox_scheduler import Scheduler
from scenarios import build_timeout_workload, build_two_chain_workload


def show(result, title):
    print(f"== {title} ==")
    for step in result.steps:
        print(f"step {step.index}:")
        for call_id in step.timeouts:
            print(f"  timeout cancels call {call_id}")
        for d in step.dispatches:
            print(
                f"  {d.service}: dispatch {d.msg_id} "
                f"(kind={d.kind}, via={d.via}, chain={d.chain}) "
                f"stack={list(d.stack_after)} waiting_on={d.waiting_on}"
            )
    print(f"status: {result.status}")
    print(f"completed root messages: {sorted(result.results)}")
    if result.deadlock:
        print(f"wait-for edges: {list(result.deadlock.waiting_edges)}")
        print(f"minimal blocking cycle: {list(result.deadlock.minimal_cycle)}")
        print(f"undeliverable queued messages: {list(result.deadlock.queued)}")
    if result.cancelled:
        print(f"cancelled frames: {result.cancelled}")
    if result.archived_returns:
        print(f"archived late returns: {result.archived_returns}")
    print()


if __name__ == "__main__":
    show(Scheduler(build_two_chain_workload()).run(),
         "two chains through alpha/beta (chain-1 legal, chain-2 foreign identity)")
    show(Scheduler(build_timeout_workload()).run(),
         "timeout cancels the outer frame; late inner return is archived")
