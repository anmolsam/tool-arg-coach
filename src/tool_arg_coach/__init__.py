"""Pre-dispatch validation and retry coaching for agent tool calls."""

from ._json import InputError, loads_json
from .coach import Coach
from .contracts import (
    ContractError,
    Contracts,
    Schema,
    from_function_definitions,
    from_mcp_tools,
    load_contracts,
    loads_contracts,
    validate_contracts,
)
from .validate import Issue, Result, validate

__all__ = [
    "Coach",
    "ContractError",
    "Contracts",
    "InputError",
    "Issue",
    "Result",
    "Schema",
    "from_function_definitions",
    "from_mcp_tools",
    "load_contracts",
    "loads_contracts",
    "loads_json",
    "validate",
    "validate_contracts",
]
