"""Worker entry point.

E0-01 provides only the process boundary. Durable job/outbox primitives, leases, and
idempotent handlers arrive in E0-05; no queue client is wired here yet, so the worker
refuses to pretend it is consuming jobs.
"""

import argparse
import logging
from collections.abc import Callable, Mapping, Sequence

logger = logging.getLogger("enduranceos.worker")

# job type -> handler. Empty until E0-05 registers idempotent handlers.
HANDLERS: Mapping[str, Callable[..., object]] = {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="enduranceos-worker")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Start, report registered handlers, and exit (smoke check).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logger.info("worker starting; registered_handlers=%d", len(HANDLERS))
    if args.once:
        return 0
    # No queue adapter exists yet (E0-05). Exit non-zero rather than idle silently.
    logger.error("no queue adapter configured; continuous mode unavailable until E0-05")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
