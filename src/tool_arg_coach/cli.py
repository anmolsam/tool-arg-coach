"""Machine-readable commands for contract files and proposed calls."""

import argparse
import sys
from collections.abc import Sequence

from ._json import InputError, encode, loads_json
from .coach import Coach
from .contracts import ContractError, load_contracts
from .validate import collect, result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tool-arg-coach", description="Check tool arguments before dispatch."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("lint", "validate a contract file"),
        ("check", "check one arguments object from stdin"),
        ("stream", "check JSONL calls from stdin, tracking retries"),
        ("describe", "print the schema for one tool"),
    ):
        command = commands.add_parser(name, help=help_text, allow_abbrev=False)
        command.add_argument("contracts", metavar="tools.json")
        if name in ("describe", "check"):
            command.add_argument("--tool", required=True)
        if name == "stream":
            command.add_argument("--repeat-limit", type=int, default=2)
    return parser


def _arguments(value: object, path: str = "") -> dict[str, object]:
    if not isinstance(value, dict):
        raise InputError(path, "expected an arguments object")
    return value


def _stream(coach: Coach) -> int:
    status = 0
    for line, raw in enumerate(sys.stdin.buffer, 1):
        try:
            record = loads_json(raw)
            if not isinstance(record, dict):
                raise InputError("", "expected a record object")
            for field in ("chain_id", "tool", "arguments"):
                if field not in record:
                    raise InputError(f"/{field}", "required record field")
            arguments = _arguments(record["arguments"], "/arguments")
            checked = coach.check(record["tool"], arguments, record["chain_id"])
            output = encode(checked)
        except InputError as exc:
            print(f"line {line} - {exc}", file=sys.stderr)
            status = 2
            continue
        print(output, flush=True)
        if not checked["valid"] and status == 0:
            status = 1
    return status


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        contracts = load_contracts(args.contracts)
        if args.command == "lint":
            print(encode({"valid": True, "tool_count": len(contracts)}))
            return 0
        if args.command == "stream":
            if args.repeat_limit < 1:
                raise InputError("", "--repeat-limit must be a positive integer")
            return _stream(Coach(contracts, repeat_limit=args.repeat_limit))
        if not args.tool.strip():
            raise InputError("/tool", "expected a non-empty tool name")
        if args.command == "describe":
            if args.tool not in contracts:
                raise InputError("/tool", "unknown tool")
            print(encode(contracts[args.tool]))
            return 0

        arguments = _arguments(loads_json(sys.stdin.buffer.read()))
        issues = collect(contracts.get(args.tool), arguments, contracts)
        print(encode(result(issues, tool=args.tool)))
        return int(bool(issues))
    except ContractError as exc:
        print(f"invalid contract at {exc}", file=sys.stderr)
    except InputError as exc:
        print(f"invalid input at {exc}", file=sys.stderr)
    except OSError as exc:
        print(f"I/O error - {exc.strerror}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
