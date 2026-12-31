# tool-arg-coach

Check an agent's proposed tool call before dispatch. The first typo gets a repair
hint. Repeating it prompts clarification. A corrected call can proceed immediately.

The library and CLI run locally on Python 3.10+ using only the standard library.
They never execute tools, contact models, access the network, or change arguments.

## Try it

Run directly from a checkout without installing anything or going online.

```sh
PYTHONPATH=src python3.11 -m tool_arg_coach lint examples/tools.json
```

From the repository root, install into a virtual environment and check a call.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install .
tool-arg-coach lint examples/tools.json
tool-arg-coach describe examples/tools.json --tool search
printf '%s\n' '{"query":"walking trails","limit":5}' |
  tool-arg-coach check examples/tools.json --tool search
```

To follow one invocation through three attempts, run the bundled JSONL fixture.

```sh
tool-arg-coach stream examples/tools.json --repeat-limit 2 < examples/calls.jsonl
```

| Attempt | Field sent | Action | Consecutive failures |
| --- | --- | --- | --- |
| 1 | `qurey` | `repair` | 1 |
| 2 | `qurey` with a different value | `clarify` | 2 |
| 3 | `query` | `dispatch` | 0 |

The stream exits with **1** because two proposals were invalid. The final result
is valid.

## Agent loop

Use one `Coach` across retries. Give each logical invocation a stable, non-empty
string `chain_id`. This example uses the fixture as the agent and collects only
the arguments the application may dispatch.

```python
from pathlib import Path

from tool_arg_coach import Coach, load_contracts, loads_json, validate

contracts = load_contracts("examples/tools.json")
coach = Coach(contracts, repeat_limit=2, max_chains=1000)
ready = []

for line in Path("examples/calls.jsonl").read_text(encoding="utf-8").splitlines():
    proposal = loads_json(line)
    assert isinstance(proposal, dict)
    result = coach.check(**proposal)
    if result["action"] == "dispatch":
        ready.append((result["tool"], proposal["arguments"]))
    elif result["action"] == "repair":
        print(result["feedback"])  # Give this feedback to the agent.
    else:
        print(result["feedback"])  # Seek clarification before another attempt.

assert ready == [("search", {"query": "walking trails"})]
assert validate(contracts["search"], {"query": "trails"})["valid"]
```

In a live loop, dispatch the original arguments only on `dispatch`. For
`clarify`, obtain the missing information or consult the contract before
resuming. The host owns authorization and execution.

Each coach keeps a separate fingerprint per chain and tool, using the ordered
issue codes, paths and expected constraints in canonical JSON. Values, observed
types and hint wording do not affect the fingerprint. A different error set
starts at one, even after a partial fix. The action becomes `clarify` at
`repeat_limit` and stays there for further identical failures.

A valid call or `coach.reset(chain_id)` clears the entire chain. The least
recently used pending chain is evicted when `max_chains` is exceeded. Both
limits must be positive integers. State lives only in this coach instance.

## Contracts

A contract file is a UTF-8 JSON object mapping non-empty tool names to schemas.
Each root must declare `"type": "object"`. See [tools.json](examples/tools.json)
for a complete example.

| Applies to | Supported keywords and behavior |
| --- | --- |
| All schemas | `type` names one of `object`, `array`, `string`, `integer`, `number`, `boolean`, `null`. An optional `enum` is a non-empty array of distinct JSON values. |
| Objects | `properties` maps names to schemas. `required` lists distinct names. Boolean `additionalProperties` defaults to true. |
| Arrays | `items` is a single schema for all elements. `minItems` and `maxItems` bound the count. |
| Strings | `minLength` and `maxLength` count Unicode code points. |
| Integers and numbers | `minimum` and `maximum` are inclusive. A number with no fractional part qualifies as an integer. Booleans are separate. |
| Annotations | `title` and `description` are strings. `default` may be any JSON value and is never inserted. |

Bounds on lengths and counts are non-negative integers. A nested schema may
omit `type`, in which case each type-specific constraint applies only to matching
values. A missing property differs from a property set to `null`.

Loading rejects unsupported keywords, constraints incompatible with a declared
type, contradictory bounds, duplicate keys and non-finite numbers.
`ContractError.path` points at the offending location, such as
`/search/properties/query/pattern`. The subset excludes references, schema
composition, type unions, patterns, formats and schema-valued
`additionalProperties`.

Use `load_contracts(path)` for a file, `loads_contracts(text)` for raw JSON, or
`validate_contracts(mapping)` for an independent checked copy. Duplicate keys
can only be detected before a decoder discards them. Use `loads_json(text)`
or the CLI for strict decoding of raw calls. Malformed data raises `InputError`, a
`ValueError` subclass. `ContractError` specializes it for contracts.

### Definition adapters

Pass a single definition or a list of definitions. The function adapter accepts
both direct `name` and `parameters` pairs and wrapped function tools. The MCP
adapter reads `name` and `inputSchema`. Both check the extracted schemas and
reject duplicate tool names.

```python
from tool_arg_coach import from_function_definitions, from_mcp_tools

schema = {"type": "object", "properties": {"query": {"type": "string"}}}
function = {"name": "search", "parameters": schema}
wrapped = {"type": "function", "function": function}
mcp = {"name": "search", "inputSchema": schema}

assert from_function_definitions([wrapped]) == from_mcp_tools([mcp])
```

## Results and diagnostics

`validate(contract, arguments)` performs a stateless check. It returns the same
JSON-compatible dictionary as `coach.check(tool, arguments, chain_id)`, with
`tool` and `chain_id` set to `None`. A stateless failure always requests repair.

```json
{"action":"dispatch","chain_id":"lookup-1","consecutive_failures":0,"feedback":"","issues":[],"tool":"search","valid":true}
```

Each issue contains `code`, `path`, `expected`, `actual_type` and `hint`. Issues
are sorted by path and code. JSON Pointers use the empty string for the root,
`~0` for `~` and `~1` for `/`. Array indexes are zero-based.

- `missing_required` gives the type and description when available.
- `unexpected_field` suggests a rename only for a unique closest absent sibling
  within two case-insensitive Levenshtein edits. An exact case-insensitive match
  wins over longer distances.
- `type_mismatch` stops checks on that value. Independent siblings still run.
- `invalid_enum` lists choices in declaration order. Bounds use their keyword as
  the code and their numeric limit as `expected`.
- `unknown_tool` lists the available tool names in sorted order.

Feedback combines the ordered hints. Diagnostics omit supplied argument values.
Field names, tool names, chain identifiers, schema descriptions and allowed
choices can appear in output. Keep sensitive information out of these locations.

## CLI behavior

All commands also work with `python -m tool_arg_coach`. Stdout contains compact,
deterministic JSON. Input diagnostics go to stderr.

- `lint FILE` reports `valid` and `tool_count`.
- `describe FILE --tool NAME` prints that tool's checked schema.
- `check FILE --tool NAME` reads one arguments object from stdin and emits one
  result with a null chain ID.
- `stream FILE [--repeat-limit N]` reads one object per line with non-empty
  string fields `chain_id` and `tool` and an object field `arguments`. It flushes
  a result for each well-formed record. Malformed lines, including blank ones,
  get a line-numbered diagnostic and leave retry state unchanged. Reading
  continues with the next line.

Exit status is **0** on success, **1** if any call failed validation, or **2**
for malformed input, contract errors, I/O errors or usage errors. Status 2 takes
precedence. JSON numbers and nesting are subject to Python's parser limits.

## Development

```sh
python -m pip install -e '.[dev]'
python -m unittest discover -s tests
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy --strict src tests
```

The test suite runs offline. See the [MIT license](LICENSE).
