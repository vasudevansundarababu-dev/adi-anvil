"""E-017: the RL Gym runner as its own process (`python -m anvil.rlgym.runs.runner`).

Run it beside an API started with RLGYM_RUNNER=off. It runs the run coordinator, the lane workers, the scorer, and the
verification and action job loops: everything the API's startup ran before. Only one process coordinates (a database
advisory lock); start more processes with RLGYM_RUNNER=workers to add lane workers only, as GCP's worker jobs will.
Today's single-process mode (the API with RLGYM_RUNNER unset or "on") still works and is the local default.
"""

import logging
import os
import signal
import sys
import time


def main():
    os.environ.setdefault("RLGYM_V2", "1")
    mode = os.environ.get("RLGYM_RUNNER", "on")
    if mode not in ("on", "workers"):
        sys.exit(f"RLGYM_RUNNER={mode}: this process would run nothing (use on or workers)")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from anvil.rlgym.actions import start_action_runner
    from anvil.rlgym.runs import worker
    from anvil.rlgym.verification.jobs import start_verification_runner

    if mode == "on" and not worker.hold_coordinator_lock():
        sys.exit(
            "Another process already coordinates the RL Gym runner (the API with RLGYM_RUNNER on, or another runner). "
            "Start this one with RLGYM_RUNNER=workers, or set RLGYM_RUNNER=off on the API."
        )
    threads = worker.start_runner(mode=mode)
    if mode == "on":
        start_verification_runner()
        start_action_runner()
    logging.getLogger("anvil.rlgym.runner").info("runner process up: %d threads", len(threads))
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    while not stop:
        time.sleep(1)
    # Daemon threads end with the process; a running episode's lease expires and is requeued (D-173).


if __name__ == "__main__":
    main()
