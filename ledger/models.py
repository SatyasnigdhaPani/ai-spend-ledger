"""The three kinds of record the ledger works with."""
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

# One token type per separately priced thing. Providers report these differently;
# connectors convert to this set so nothing is counted twice.
TOKEN_TYPES = ("uncached_input", "cache_read", "cache_write_5m", "cache_write_1h", "output")
TokenType = Literal["uncached_input", "cache_read", "cache_write_5m", "cache_write_1h", "output"]


class UsageRow(BaseModel):
    """What the provider says was used (usage API)."""
    day: date
    provider: str
    model: str
    workspace_id: str = "default"
    api_key_id: str = "unknown"
    token_type: TokenType
    tokens: int = Field(ge=0)


class InvoiceRow(BaseModel):
    """What the provider charged (cost API). token_type is None for non-token charges."""
    day: date
    provider: str
    model: str = ""
    workspace_id: str = "default"
    token_type: TokenType | None = None
    description: str = ""
    amount_usd: float


class CallEvent(BaseModel):
    """One LLM call as logged by our own wrapper, with the owner attached."""
    ts: datetime
    provider: str
    model: str
    api_key_id: str
    request_id: str
    workspace_id: str = "default"
    team: str = ""
    feature: str = ""
    status: Literal["ok", "timeout", "error"] = "ok"
    uncached_input: int = Field(0, ge=0)
    cache_read: int = Field(0, ge=0)
    cache_write_5m: int = Field(0, ge=0)
    cache_write_1h: int = Field(0, ge=0)
    output: int = Field(0, ge=0)

    def tokens(self) -> dict[str, int]:
        return {t: getattr(self, t) for t in TOKEN_TYPES}
