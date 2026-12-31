import json
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
TOOLS = str(EXAMPLES / "tools.json")
COMMAND = [sys.executable, "-m", "tool_arg_coach"]


def cli(
    *args: str, data: bytes = b"", seed: str = "1"
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [*COMMAND, *args],
        input=data,
        capture_output=True,
        timeout=10,
        env={**os.environ, "PYTHONHASHSEED": seed},
    )


class CliTests(unittest.TestCase):
    def test_lint_and_describe(self) -> None:
        lint = cli("lint", TOOLS)
        self.assertEqual(lint.returncode, 0)
        self.assertEqual(lint.stderr, b"")
        self.assertEqual(json.loads(lint.stdout), {"tool_count": 2, "valid": True})
        describe = cli("describe", TOOLS, "--tool", "search")
        self.assertEqual(describe.returncode, 0)
        self.assertEqual(describe.stderr, b"")
        self.assertEqual(
            json.loads(describe.stdout), json.loads(Path(TOOLS).read_bytes())["search"]
        )

    def test_check_result_and_exit_codes(self) -> None:
        args = ("check", TOOLS, "--tool", "search")
        good = cli(*args, data=b'{"query":"VALUE_ONE"}')
        self.assertEqual(good.returncode, 0)
        self.assertEqual(good.stderr, b"")
        self.assertEqual(
            json.loads(good.stdout),
            {
                "tool": "search",
                "chain_id": None,
                "valid": True,
                "action": "dispatch",
                "consecutive_failures": 0,
                "feedback": "",
                "issues": [],
            },
        )
        bad = cli(*args, data=b'{"qurey":"VALUE_TWO"}')
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(bad.stderr, b"")
        result = json.loads(bad.stdout)
        self.assertFalse(result["valid"])
        self.assertEqual(result["action"], "repair")
        self.assertEqual([i["path"] for i in result["issues"]], ["/query", "/qurey"])
        self.assertNotIn(b"VALUE_", good.stdout + bad.stdout)
        other = cli("check", TOOLS, "--tool", "missing", data=b"{}")
        self.assertEqual(other.returncode, 1)
        self.assertEqual(other.stderr, b"")
        self.assertEqual(json.loads(other.stdout)["issues"][0]["code"], "unknown_tool")

    def test_strict_input_and_redaction(self) -> None:
        for data in (
            b"",
            b"\xff",
            b"{} {}",
            b"null",
            b"[]",
            b'{"query":"VALUE_ONE","query":"VALUE_TWO"}',
            b'{"query":"VALUE_ONE","extra":[{"a":1,"a":2}]}',
            b'{"query":"VALUE_ONE", VALUE_TWO}',
            b'{"query":"VALUE_ONE","extra":NaN}',
            b'{"query":"VALUE_ONE","limit":Infinity}',
            b'{"query":"VALUE_ONE","limit":1e9999}',
        ):
            with self.subTest(data=data):
                proc = cli("check", TOOLS, "--tool", "search", data=data)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, b"")
                self.assertTrue(proc.stderr)
                self.assertNotIn(b"VALUE_", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_bad_contract_paths_and_missing_file(self) -> None:
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "tools.json"
            missing = cli("lint", str(file))
            self.assertEqual(missing.returncode, 2)
            self.assertEqual(missing.stdout, b"")
            self.assertIn(b"I/O error", missing.stderr)
            for data, path in (
                (b'{"a":{"type":"object","pattern":"x"}}', b"/a/pattern"),
                (b'{"a":{"type":"object","type":"array"}}', b"/a/type"),
                (b'{"a":{"type":"object","default":[-Infinity]}}', b"/a/default/0"),
                (
                    b'{"a":{"type":"object","properties":{"~/":0}}}',
                    b"/a/properties/~0~1",
                ),
                (b'{"a":', b"invalid JSON"),
            ):
                with self.subTest(data=data):
                    file.write_bytes(data)
                    failure = cli("lint", str(file))
                    self.assertEqual(failure.returncode, 2)
                    self.assertEqual(failure.stdout, b"")
                    self.assertIn(path, failure.stderr)
                    self.assertNotIn(b"Traceback", failure.stderr)

    def test_usage_errors(self) -> None:
        for args in (
            (),
            ("check", TOOLS),
            ("check", TOOLS, "--tool", ""),
            ("describe", TOOLS, "--tool", "missing"),
            ("stream", TOOLS, "--repeat-limit", "0"),
            ("stream", TOOLS, "--repeat-limit", "no"),
        ):
            with self.subTest(args=args):
                failure = cli(*args)
                self.assertEqual(failure.returncode, 2)
                self.assertEqual(failure.stdout, b"")
                self.assertTrue(failure.stderr)
                self.assertNotIn(b"Traceback", failure.stderr)

    def test_deep_enum_comparisons_and_decoder_limit(self) -> None:
        nested = b'{"k":' * 600 + b"0" + b"}" * 600
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "tools.json"
            file.write_bytes(b'{"t":{"type":"object","enum":[' + nested + b"]}}")
            args = ("check", str(file), "--tool", "t")
            same = cli(*args, data=nested)
            self.assertEqual(same.returncode, 0, same.stderr)
            different = cli(*args, data=b"{}")
            self.assertEqual(different.returncode, 1, different.stderr)
            self.assertIn(b"invalid_enum", different.stdout)
        too_deep = b'{"query":' + b"[" * 3000 + b"0" + b"]" * 3000 + b"}"
        malformed = cli("check", TOOLS, "--tool", "search", data=too_deep)
        self.assertEqual(malformed.returncode, 2)
        self.assertIn(b"nesting too deep", malformed.stderr)
        self.assertNotIn(b"Traceback", malformed.stderr)

    def test_stream_fixture_is_byte_identical_across_processes(self) -> None:
        fixture = (EXAMPLES / "calls.jsonl").read_bytes()
        args = ("stream", TOOLS, "--repeat-limit", "2")
        first = cli(*args, data=fixture)
        second = cli(*args, data=fixture, seed="87")
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(first.returncode, 1)
        self.assertEqual(first.stderr, b"")
        records = [json.loads(raw) for raw in first.stdout.splitlines()]
        self.assertEqual(
            [r["action"] for r in records], ["repair", "clarify", "dispatch"]
        )
        self.assertEqual([r["consecutive_failures"] for r in records], [1, 2, 0])
        self.assertTrue(all(r["chain_id"] == "lookup-1" for r in records))
        self.assertNotIn(b"walking trails", first.stdout)

    def test_stream_limit_and_interleaving(self) -> None:
        source = b"".join(
            json.dumps({"chain_id": chain, "tool": "search", "arguments": {}}).encode()
            + b"\n"
            for chain in ("a", "b", "a", "a", "b")
        )
        proc = cli("stream", TOOLS, "--repeat-limit", "3", data=source)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(
            [json.loads(raw)["action"] for raw in proc.stdout.splitlines()],
            ["repair", "repair", "repair", "clarify", "repair"],
        )

    def test_stream_line_numbers_recovery_and_status_precedence(self) -> None:
        proposal = b'{"chain_id":"a","tool":"search","arguments":{}}'
        lines = [
            proposal,
            b'{"malformed": "VALUE_ONE"',
            b'{"chain_id":"a","tool":"search","arguments":{"x":1,"x":2}}',
            b'{"chain_id":"a","tool":"search","arguments":{"x":NaN}}',
            b'{"tool":"search","arguments":{}}',
            b'{"chain_id":"a","tool":true,"arguments":{}}',
            b'{"chain_id":null,"tool":"search","arguments":{}}',
            b'{"chain_id":"a","tool":"search","arguments":[]}',
            b"[]",
            b"",
            b"\xff",
            proposal,
        ]
        proc = cli("stream", TOOLS, data=b"\n".join(lines))
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(b"VALUE_ONE", proc.stdout + proc.stderr)
        self.assertEqual(
            [json.loads(raw)["action"] for raw in proc.stdout.splitlines()],
            ["repair", "clarify"],
        )
        errors = proc.stderr.decode().splitlines()
        self.assertEqual(len(errors), 10)
        for number, text in enumerate(errors, 2):
            self.assertTrue(text.startswith(f"line {number} - "), text)
        self.assertIn("/arguments/x", errors[1])

    def test_stream_flushes_before_next_input(self) -> None:
        line = b'{"chain_id":"a","tool":"read","arguments":{"ids":[1]}}\n'
        with (
            ThreadPoolExecutor(max_workers=1) as reader,
            subprocess.Popen(
                [*COMMAND, "stream", TOOLS],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as process,
        ):
            assert process.stdin and process.stdout and process.stderr
            try:
                for _ in range(2):
                    process.stdin.write(line)
                    process.stdin.flush()
                    raw = reader.submit(process.stdout.readline).result(timeout=5)
                    self.assertEqual(json.loads(raw)["action"], "dispatch")
                process.stdin.close()
                self.assertEqual(process.wait(timeout=5), 0)
                self.assertEqual(process.stderr.read(), b"")
            finally:
                if process.poll() is None:
                    process.kill()
