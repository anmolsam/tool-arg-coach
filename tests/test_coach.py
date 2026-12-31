import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from tool_arg_coach import Coach, ContractError, InputError, load_contracts, loads_json

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class CoachTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tools = load_contracts(EXAMPLES / "tools.json")
        self.coach = Coach(self.tools)

    def test_identical_errors_ignore_values_and_actual_types(self) -> None:
        for count, value in enumerate(("first", "second", False, None), 1):
            result = self.coach.check(
                "search", {"query": "sample", "limit": value}, "one"
            )
            self.assertEqual(result["tool"], "search")
            self.assertEqual(result["chain_id"], "one")
            self.assertFalse(result["valid"])
            self.assertEqual(result["consecutive_failures"], count)
            self.assertEqual(result["action"], "repair" if count == 1 else "clarify")
            self.assertEqual(result["issues"][0]["path"], "/limit")
            self.assertNotIn("sample", json.dumps(result))
            if count > 1:
                self.assertIn("/limit", result["feedback"])
                self.assertIn("missing information", result["feedback"])
                self.assertIn("consult the contract", result["feedback"])

    def test_interleaved_chain_and_tool_isolation(self) -> None:
        for chain, tool, count in [
            ("a", "search", 1),
            ("b", "search", 1),
            ("a", "read", 1),
            ("b", "read", 1),
            ("a", "search", 2),
            ("a", "read", 2),
            ("b", "search", 2),
            ("a", "read", 3),
            ("b", "read", 2),
        ]:
            with self.subTest(chain=chain, tool=tool, count=count):
                result = self.coach.check(tool, {}, chain)
                self.assertEqual(result["consecutive_failures"], count)

    def test_changed_fingerprint_and_partial_correction_restart_at_one(self) -> None:
        coach = Coach(self.tools, repeat_limit=3)
        attempts = [
            ({"limit": 0, "qurey": "x"}, 1),
            ({"qurey": "y", "limit": -5}, 2),
            ({"limit": 0, "query": "x"}, 1),
            ({"limit": -2, "query": "y"}, 2),
            ({"limit": 51, "query": "y"}, 1),
            ({"limit": 52, "query": "z"}, 2),
            ({"limit": 53, "query": "z"}, 3),
            ({"limit": 54, "query": "z"}, 4),
            ({"limit": 0, "query": "x"}, 1),
        ]
        for args, count in attempts:
            result = coach.check("search", args, "retry")
            self.assertEqual(result["consecutive_failures"], count)
            self.assertEqual(result["action"], "clarify" if count >= 3 else "repair")

    def test_limit_one_recovery_and_clearing(self) -> None:
        coach = Coach(self.tools, repeat_limit=1)
        self.assertEqual(coach.check("search", {}, "a")["action"], "clarify")
        self.assertEqual(coach.check("read", {}, "a")["action"], "clarify")
        coach.check("search", {}, "b")
        self.assertEqual(
            coach.check("search", {"query": "x"}, "a"),
            {
                "tool": "search",
                "chain_id": "a",
                "valid": True,
                "action": "dispatch",
                "consecutive_failures": 0,
                "issues": [],
                "feedback": "",
            },
        )
        self.assertEqual(coach.check("search", {}, "a")["consecutive_failures"], 1)
        self.assertEqual(coach.check("read", {}, "a")["consecutive_failures"], 1)
        self.assertEqual(coach.check("search", {}, "b")["consecutive_failures"], 2)

    def test_reset_only_affects_selected_chain(self) -> None:
        for chain in ("a", "b"):
            self.coach.check("search", {}, chain)
            self.coach.check("read", {}, chain)
        self.coach.reset("a")
        self.coach.reset("a")
        self.coach.reset("absent")
        for tool in self.tools:
            self.assertEqual(self.coach.check(tool, {}, "a")["action"], "repair")
            self.assertEqual(self.coach.check(tool, {}, "b")["action"], "clarify")

    def test_lru_eviction_counts_whole_chains(self) -> None:
        coach = Coach(self.tools, max_chains=2)
        for chain, tool, count in [
            ("a", "search", 1),
            ("a", "read", 1),
            ("b", "search", 1),
            ("b", "read", 1),
            ("a", "search", 2),
            ("c", "search", 1),
            ("a", "read", 2),
            ("b", "read", 1),
            ("b", "search", 1),
        ]:
            self.assertEqual(
                coach.check(tool, {}, chain)["consecutive_failures"], count
            )

    def test_valid_and_malformed_inputs_do_not_evict_others(self) -> None:
        coach = Coach(self.tools, max_chains=1)
        coach.check("search", {}, "pending")
        coach.check("search", {"query": "ok"}, "other")
        with self.assertRaises(InputError):
            coach.check("search", {"limit": float("nan")}, "other")
        self.assertEqual(coach.check("search", {}, "pending")["action"], "clarify")

    def test_unknown_tools_have_sorted_candidates_and_separate_retries(self) -> None:
        unknown = self.coach.check("missing", {"x": "VALUE_ONE"}, "c")
        self.assertFalse(unknown["valid"])
        self.assertEqual(unknown["action"], "repair")
        self.assertNotIn("VALUE_ONE", json.dumps(unknown))
        (issue,) = unknown["issues"]
        self.assertEqual(issue["code"], "unknown_tool")
        self.assertEqual(issue["path"], "")
        self.assertEqual(issue["expected"], ["read", "search"])
        self.assertIn("read", unknown["feedback"])
        self.assertIn("search", unknown["feedback"])
        self.assertEqual(self.coach.check("other", {}, "c")["action"], "repair")
        self.assertEqual(self.coach.check("missing", {}, "c")["action"], "clarify")
        self.assertTrue(self.coach.check("read", {"ids": [1]}, "c")["valid"])

    def test_caller_mutations_do_not_rewrite_contract_or_history(self) -> None:
        self.tools["search"]["properties"]["scope"]["enum"].append("bad")
        args = {"query": "x", "scope": "bad"}
        result = self.coach.check("search", args, "first")
        options = result["issues"][0]["expected"]
        assert isinstance(options, list)
        options.append("bad")
        result["issues"].clear()
        again = self.coach.check("search", args, "first")
        self.assertEqual(again["action"], "clarify")
        self.assertEqual(again["issues"][0]["expected"], ["title", "body", "all"])
        self.assertEqual(
            Coach(self.tools).check("search", args, "first")["action"], "dispatch"
        )

    def test_configuration_and_identifiers(self) -> None:
        for invalid in (-1, 0, True):
            with self.assertRaises(ValueError):
                Coach(self.tools, repeat_limit=invalid)
            with self.assertRaises(ValueError):
                Coach(self.tools, max_chains=invalid)
        with self.assertRaises(ContractError):
            Coach({"bad": {"type": "integer"}})
        with self.assertRaises(InputError):
            self.coach.check("", {}, "c")
        with self.assertRaises(InputError):
            self.coach.check("search", {}, "   ")


class AgentLoopTests(unittest.TestCase):
    def test_retry_fixture_dispatches_exactly_once(self) -> None:
        coach = Coach(load_contracts(EXAMPLES / "tools.json"))
        downstream = Mock()
        outcomes = []
        for line in (EXAMPLES / "calls.jsonl").read_text(encoding="utf-8").splitlines():
            proposal = loads_json(line)
            assert isinstance(proposal, dict)
            result = coach.check(**proposal)
            outcomes.append(result)
            if result["action"] == "dispatch":
                downstream(**proposal["arguments"])

        self.assertEqual(
            [r["action"] for r in outcomes], ["repair", "clarify", "dispatch"]
        )
        self.assertEqual([r["consecutive_failures"] for r in outcomes], [1, 2, 0])
        self.assertIn('Rename this field to "query"', outcomes[0]["feedback"])
        self.assertIn("/qurey", outcomes[1]["feedback"])
        self.assertIn("/query", outcomes[1]["feedback"])
        downstream.assert_called_once_with(query="walking trails")
