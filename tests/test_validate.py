import json
import unittest
from copy import deepcopy

from tool_arg_coach import InputError, Result, Schema, loads_json, validate


def with_field(field: Schema, value: object) -> Result:
    return validate({"type": "object", "properties": {"x": field}}, {"x": value})


class ValidationTests(unittest.TestCase):
    def test_strict_decoding_before_argument_validation(self) -> None:
        args = loads_json(b'{"count":2,"extra":[null,false]}')
        self.assertEqual(args, {"count": 2, "extra": [None, False]})
        for raw in (
            '{"nested":[{"x":0,"x":1}]}',
            '{"nested":[{"x":-Infinity}]}',
            '{"nested":[{"x":1e999}]}',
        ):
            with self.subTest(raw=raw), self.assertRaises(InputError) as failure:
                loads_json(raw)
            self.assertEqual(failure.exception.path, "/nested/0/x")

    def test_stateless_valid_and_invalid_results(self) -> None:
        self.assertEqual(
            validate({"type": "object"}, {}),
            {
                "tool": None,
                "chain_id": None,
                "valid": True,
                "action": "dispatch",
                "issues": [],
                "feedback": "",
                "consecutive_failures": 0,
            },
        )
        for _ in range(2):
            failure = validate({"type": "object"}, [])
            self.assertFalse(failure["valid"])
            self.assertEqual(failure["action"], "repair")
            self.assertEqual(failure["consecutive_failures"], 1)
            self.assertEqual(failure["issues"][0]["path"], "")
            self.assertEqual(failure["issues"][0]["actual_type"], "array")
            self.assertEqual(failure["issues"][0]["expected"], "object")

    def test_types_and_no_coercion(self) -> None:
        cases: list[tuple[str, object, object, str]] = [
            ("object", {}, [], "array"),
            ("array", [], {}, "object"),
            ("string", "12", 12, "integer"),
            ("integer", 2, "2", "string"),
            ("integer", -2, True, "boolean"),
            ("integer", 3.0, 3.1, "number"),
            ("number", 1.25, False, "boolean"),
            ("number", -2, "1", "string"),
            ("boolean", False, 0, "integer"),
            ("null", None, "null", "string"),
        ]
        for kind, good, bad, actual in cases:
            with self.subTest(kind=kind, bad=bad):
                self.assertTrue(with_field({"type": kind}, good)["valid"])
                (issue,) = with_field({"type": kind}, bad)["issues"]
                self.assertEqual(issue["code"], "type_mismatch")
                self.assertEqual(issue["actual_type"], actual)
                self.assertEqual(issue["expected"], kind)
                self.assertIn(kind, issue["hint"])

    def test_missing_null_empty_and_default_are_distinct(self) -> None:
        contract: Schema = {
            "type": "object",
            "required": ["name", "deleted"],
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Short label.",
                    "default": "never inserted",
                },
                "deleted": {"type": "null"},
            },
        }
        args = {"deleted": None}
        (missing,) = validate(contract, args)["issues"]
        self.assertEqual(missing["path"], "/name")
        self.assertEqual(missing["code"], "missing_required")
        self.assertEqual(missing["actual_type"], "missing")
        self.assertEqual(missing["expected"], "string")
        self.assertIn("string", missing["hint"])
        self.assertIn("Short label.", missing["hint"])
        self.assertNotIn("never inserted", missing["hint"])
        self.assertEqual(args, {"deleted": None})
        (null,) = validate(contract, {"deleted": None, "name": None})["issues"]
        self.assertEqual(null["code"], "type_mismatch")
        self.assertEqual(null["actual_type"], "null")
        self.assertTrue(validate(contract, {"deleted": None, "name": ""})["valid"])

    def test_inclusive_bounds(self) -> None:
        cases: list[tuple[str, str, str, int | float, object, object, object]] = [
            ("number", "minimum", "maximum", 1.25, 1.25, -1, 2),
            ("integer", "minimum", "maximum", 0, 0, -1, 1),
            ("string", "minLength", "maxLength", 2, "λβ", "a", "abc"),
            ("array", "minItems", "maxItems", 1, [{}], [], [1, 2]),
        ]
        for kind, lo, hi, limit, exact, below, above in cases:
            field = {"type": kind, lo: limit, hi: limit}
            self.assertTrue(with_field(field, exact)["valid"])
            for keyword, bad in ((lo, below), (hi, above)):
                with self.subTest(keyword=keyword):
                    (issue,) = with_field(field, bad)["issues"]
                    self.assertEqual(issue["code"], keyword)
                    self.assertEqual(issue["expected"], limit)
                    self.assertIn(keyword, issue["hint"])
                    self.assertIn(str(limit), issue["hint"])

    def test_nested_objects_arrays_and_pointer_escaping(self) -> None:
        item = {
            "type": "object",
            "properties": {"a~b/c": {"type": "integer", "minimum": 1}},
            "required": ["a~b/c"],
            "additionalProperties": False,
        }
        schema = {
            "type": "object",
            "properties": {
                "~/": {"type": "array", "items": item, "maxItems": 1},
                "": {"type": "null"},
            },
        }
        args = {"~/": [{"x/~1": True}, {"a~b/c": 0}, None], "": []}
        issues = validate(schema, args)["issues"]
        self.assertEqual(
            [(i["path"], i["code"]) for i in issues],
            [
                ("/", "type_mismatch"),
                ("/~0~1", "maxItems"),
                ("/~0~1/0/a~0b~1c", "missing_required"),
                ("/~0~1/0/x~1~01", "unexpected_field"),
                ("/~0~1/1/a~0b~1c", "minimum"),
                ("/~0~1/2", "type_mismatch"),
            ],
        )

    def test_type_failure_stops_only_that_branch(self) -> None:
        item = {"type": "object", "required": ["absent"], "enum": [{}]}
        schema = {
            "type": "array",
            "items": item,
            "minItems": 3,
            "enum": [[{}]],
        }
        issues = with_field(schema, ["wrong", {}])["issues"]
        self.assertEqual(
            [(issue["path"], issue["code"]) for issue in issues],
            [
                ("/x", "invalid_enum"),
                ("/x", "minItems"),
                ("/x/0", "type_mismatch"),
                ("/x/1/absent", "missing_required"),
            ],
        )
        (only,) = with_field(schema, {"other": []})["issues"]
        self.assertEqual(only["code"], "type_mismatch")

    def test_enum_identity_order_and_combined_violations(self) -> None:
        allowed = ["zebra", "blue", "amber"]
        result = with_field({"enum": allowed, "type": "string", "minLength": 4}, "x")
        enum, length = result["issues"]
        self.assertEqual(enum["code"], "invalid_enum")
        self.assertEqual(enum["expected"], allowed)
        self.assertIn('["zebra","blue","amber"]', enum["hint"])
        self.assertEqual(length["code"], "minLength")
        self.assertLess(
            result["feedback"].index(enum["hint"]),
            result["feedback"].index(length["hint"]),
        )
        self.assertFalse(with_field({"enum": [True]}, 1)["valid"])
        self.assertFalse(with_field({"enum": [0]}, False)["valid"])
        self.assertTrue(with_field({"enum": [True, 1]}, 1.0)["valid"])
        structured = {"enum": [{"a": [True, None], "b": 2}]}
        self.assertTrue(with_field(structured, {"b": 2.0, "a": [True, None]})["valid"])
        self.assertFalse(with_field(structured, {"a": [1, None], "b": 2})["valid"])

    def test_open_and_closed_objects(self) -> None:
        for field in ({"type": "object"}, {"additionalProperties": True}):
            self.assertTrue(with_field(field, {"extra": [1, {}]})["valid"])
        closed = {"type": "object", "additionalProperties": False}
        self.assertTrue(with_field(closed, {})["valid"])
        (issue,) = with_field(closed, {"extra": None})["issues"]
        self.assertEqual(issue["code"], "unexpected_field")
        self.assertEqual(issue["actual_type"], "null")
        self.assertEqual(issue["expected"], {"additionalProperties": False})
        self.assertEqual(issue["path"], "/x/extra")

    def test_untyped_subschemas_apply_only_relevant_constraints(self) -> None:
        field = {"minimum": 5, "minLength": 2, "items": {"type": "null"}}
        for value in (5, True, "ab", [None], None):
            self.assertTrue(with_field(field, value)["valid"])
        for invalid in (4, "a", [1]):
            self.assertFalse(with_field(field, invalid)["valid"])

    def test_input_order_independent_and_value_free(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "z": {"type": "string", "enum": ["red", "blue"], "maxLength": 4},
                "b": {"type": "integer"},
                "a": {"type": "array", "items": {"type": "boolean"}},
                "d": {"type": "number", "minimum": 0},
            },
            "additionalProperties": False,
        }
        args = {
            "z": "VALUE_ONE",
            "b": {"inner": "VALUE_TWO"},
            "c": "VALUE_THREE",
            "a": ["VALUE_FOUR", "VALUE_FIVE"],
            "d": -918273,
        }
        original = deepcopy(args)
        result = validate(schema, args)
        self.assertEqual(result, validate(schema, dict(reversed(list(args.items())))))
        self.assertEqual(args, original)
        self.assertEqual(
            [i["path"] for i in result["issues"]],
            ["/a/0", "/a/1", "/b", "/c", "/d", "/z", "/z"],
        )
        for issue in result["issues"]:
            self.assertEqual(
                set(issue), {"path", "code", "expected", "actual_type", "hint"}
            )
        rendered = json.dumps(result, allow_nan=False)
        for marker in ("VALUE_", "inner", "918273"):
            self.assertNotIn(marker, rendered)

    def test_non_json_python_inputs_rejected_even_in_open_fields(self) -> None:
        cycle: list[object] = []
        cycle.append(cycle)
        cases: list[object] = [
            float("nan"),
            float("inf"),
            float("-inf"),
            b"bytes",
            {0: False},
            cycle,
        ]
        for bad in cases:
            with self.subTest(value=bad), self.assertRaises(InputError) as failure:
                validate({"type": "object"}, {"extra": [bad]})
            self.assertTrue(failure.exception.path.startswith("/extra/0"))


class HintTests(unittest.TestCase):
    def suggestion(
        self, name: str, fields: list[str], present: tuple[str, ...] = ()
    ) -> str:
        field = {
            "type": "object",
            "properties": {key: {} for key in fields},
            "additionalProperties": False,
        }
        nested = {name: 0, **dict.fromkeys(present)}
        (issue,) = with_field(field, nested)["issues"]
        return issue["hint"]

    def test_unique_nearest_matching(self) -> None:
        for name, expected in (
            ("qery", "query"),
            ("QUERy", "query"),
            ("quReY", "query"),
            ("queRxyz", "query"),
            ("strasse", "Straße"),
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    self.suggestion(name, ["query", "Straße", "unrelated"]),
                    f"Rename this field to {json.dumps(expected)}.",
                )

    def test_no_distant_or_tied_suggestion(self) -> None:
        for name, fields in (
            ("cap", ["cat", "car"]),
            ("CAT", ["Cat", "cat"]),
            ("ccc", ["aaa"]),
            ("whatever", []),
        ):
            with self.subTest(name=name):
                self.assertNotIn("Rename", self.suggestion(name, fields))

    def test_present_names_excluded_and_exact_case_fold_wins(self) -> None:
        fields = ["cat", "CATs", "car"]
        self.assertIn('"cat"', self.suggestion("CAT", fields))
        self.assertNotIn("Rename", self.suggestion("CAT", ["cat"], ("cat",)))
        self.assertIn('"car"', self.suggestion("cap", ["cat", "car"], ("cat",)))
