from dataclasses import dataclass
from ..mobility_brief.contracts import Request


@dataclass(frozen=True, slots=True)
class Resolution:
    """A follow-up request resolved against stored conversation state.

    request: scope/facts/terms after inheritance, ready for the recall pipeline.
    note: receipt-facing metadata describing what was inherited.
    context_text: text carried forward so the next turn keeps the signage channel.
    """

    request: Request
    note: dict
    context_text: str
