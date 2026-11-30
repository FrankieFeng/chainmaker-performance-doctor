#!/usr/bin/env python3
"""ChainMaker Performance Doctor offline and live demo entry point."""
import argparse
import sys
from pathlib import Path

from doctor_demo.report import add_cvw_transactions, load_dataset, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    offline = modes.add_parser("offline", help="render historical artifacts")
    offline.add_argument("--input", type=Path, required=True)
    offline.add_argument("--reference", type=Path, action="append", default=[])
    offline.add_argument("--cvw-run", type=Path, help="matching CVW node_series evidence directory")
    offline.add_argument("--output", type=Path, required=True, help="path to report.html")

    live = modes.add_parser("live", help="invoke a deployed contract on a dedicated test chain")
    live.add_argument("--network", type=Path, required=True, help="dedicated network manifest JSON")
    live.add_argument("--confirm-network", required=True, help="exact dedicated network name")
    live.add_argument("--contract", required=True)
    live.add_argument("--method", required=True)
    inputs = live.add_mutually_exclusive_group()
    inputs.add_argument("--params", default="{}", help="JSON object of string parameters")
    inputs.add_argument("--params-file", type=Path)
    live.add_argument("--count", type=int, choices=range(1, 21), default=3, metavar="1..20")
    live.add_argument("--timeout", type=int, choices=range(5, 181), default=30, metavar="5..180")
    live.add_argument("--wasm", type=Path, help="local WASM for optional static analysis")
    live.add_argument("--output", type=Path, required=True, help="new evidence directory")

    args = parser.parse_args()
    try:
        if args.mode == "live":
            from doctor_demo.live import execute
            return execute(args)
        data = load_dataset(args.input.resolve())
        if args.cvw_run:
            add_cvw_transactions(data, args.cvw_run.resolve())
        references = [load_dataset(path.resolve()) for path in args.reference]
        data["command"] = sys.argv
        targets = [data, *references]
        if args.output.suffix.lower() != ".html":
            raise ValueError("--output must be an HTML file in offline mode")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        render(args.output, targets)
        print(args.output.resolve())
        return 0
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(f"doctor: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
