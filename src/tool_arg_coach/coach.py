"""Bounded, in-memory tracking of consecutive argument mistakes."""

from collections import OrderedDict

from ._json import InputError, encode
from .contracts import Contracts, validate_contracts
from .validate import Result, collect, result


class Coach:
    def __init__(
        self, contracts: Contracts, repeat_limit: int = 2, max_chains: int = 1000
    ) -> None:
        for name, value in (("repeat_limit", repeat_limit), ("max_chains", max_chains)):
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        self._contracts = validate_contracts(contracts)
        self._repeat_limit = repeat_limit
        self._max_chains = max_chains
        self._chains: OrderedDict[str, dict[str, tuple[str, int]]] = OrderedDict()

    def reset(self, chain_id: str) -> None:
        """Forget every pending tool for one logical invocation."""
        self._chains.pop(chain_id, None)

    def check(self, tool: str, arguments: object, chain_id: str) -> Result:
        """Return a recommendation without executing or editing the proposal."""
        if not isinstance(tool, str) or not tool.strip():
            raise InputError("/tool", "expected a non-empty string")
        if not isinstance(chain_id, str) or not chain_id.strip():
            raise InputError("/chain_id", "expected a non-empty string")

        schema = self._contracts.get(tool)
        issues = collect(schema, arguments, self._contracts)
        if not issues:
            self.reset(chain_id)
            return result([], tool, chain_id)

        fingerprint = encode(
            sorted((i["code"], i["path"], i["expected"]) for i in issues)
        )
        chain = self._chains.setdefault(chain_id, {})
        previous, count = chain.get(tool, ("", 0))
        count = count + 1 if previous == fingerprint else 1
        chain[tool] = (fingerprint, count)
        self._chains.move_to_end(chain_id)
        if len(self._chains) > self._max_chains:
            self._chains.popitem(last=False)
        return result(issues, tool, chain_id, count, count >= self._repeat_limit)
