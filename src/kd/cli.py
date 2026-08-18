from __future__ import annotations

import argparse
import sys

from .app import KdApp
from .kube import AuthExpired, KubectlClient, KubectlError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kd",
        description="Pick a namespace once, see it across every kube context.",
    )
    parser.add_argument("-n", "--namespace", help="open this namespace straight away")
    parser.add_argument(
        "-c",
        "--context",
        action="append",
        dest="contexts",
        help="limit to this context (repeatable); default is every context in the kubeconfig",
    )
    parser.add_argument("--kubeconfig", help="path to a kubeconfig file")
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="per-request timeout in seconds (default: 30)",
    )
    parser.add_argument("--kubectl", default="kubectl", help="kubectl binary to use")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    client = KubectlClient(
        kubeconfig=args.kubeconfig,
        timeout=args.timeout,
        binary=args.kubectl,
    )
    try:
        client.contexts()
    except AuthExpired as exc:
        print(f"kd: {exc}", file=sys.stderr)
        return 2
    except KubectlError as exc:
        print(f"kd: {exc}", file=sys.stderr)
        return 1

    app = KdApp(client=client, namespace=args.namespace, contexts=args.contexts)
    app.run()
    return app.return_code or 0


if __name__ == "__main__":
    raise SystemExit(main())
