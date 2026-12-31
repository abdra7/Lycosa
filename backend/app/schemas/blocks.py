"""The blocks of a workflow that are not agents (ADR-062): what each one can be
told to do."""

from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.schemas.task import NonBlankText

Side = Literal["yes", "no"]


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IfBlock(_Block):
    """Looks at the answer before it and sends the run one of two ways."""

    type: Literal["if"]
    # a value inside a JSON answer, such as `order.total`; empty = all of it
    field: str = Field(default="", max_length=200)
    test: Literal[
        "contains", "not_contains", "equals", "not_equals", "empty", "not_empty", "greater", "less"
    ] = "contains"
    value: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def something_to_compare(self) -> "IfBlock":
        if self.test in ("greater", "less"):
            try:
                float(self.value)
            except ValueError:
                raise ValueError("Enter a number to compare with") from None
        elif self.test not in ("empty", "not_empty") and not self.value.strip():
            raise ValueError("Enter the text to look for")
        return self


def _http_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    host = parts.netloc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("The address must start with http:// or https://")
    if "{{" in host or parts.username or parts.password:
        raise ValueError("The name of the server must be fixed, without a user name or {{…}}")
    if any(ord(c) < 32 for c in url):
        raise ValueError("The address has characters that are not allowed")
    try:
        parts.port  # noqa: B018 — raises on an out-of-range port
    except ValueError:
        raise ValueError("The port in the address is not valid") from None
    return url


class HttpHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,100}$")
    # None keeps the value that is saved. It is never sent back.
    value: Annotated[str, Field(max_length=4096, pattern=r"^[^\r\n\x00]*$")] | None = None


class HttpBlock(_Block):
    """Asks a web address; its answer goes to the next cards."""

    type: Literal["http"]
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: Annotated[str, Field(min_length=1, max_length=2000), AfterValidator(_http_url)]
    headers: list[HttpHeader] = Field(default_factory=list, max_length=20)
    body: str = Field(default="", max_length=20_000)


class Rhythm(_Block):
    """When something starts by itself, by the clock of the controller."""

    every_minutes: int | None = Field(default=None, ge=5, le=10_080)
    at: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(  # 0 is Monday
        default_factory=lambda: list(range(7)), max_length=7
    )

    @model_validator(mode="after")
    def one_rhythm(self) -> "Rhythm":
        if (self.every_minutes is None) == (self.at is None):
            raise ValueError("Choose either every so many minutes, or a time of day")
        self.days = sorted(set(self.days))
        if self.at is not None and not self.days:
            raise ValueError("Choose at least one day")
        return self


class ScheduleBlock(Rhythm):
    """Starts the cards after it by itself."""

    type: Literal["schedule"]
    text: NonBlankText = Field(max_length=10_000)  # what the agents are asked to do
    enabled: bool = True


class WebhookBlock(_Block):
    """Starts the cards after it when another app calls its address. What that
    app sends is material for them, never their instruction."""

    type: Literal["webhook"]
    text: NonBlankText = Field(max_length=10_000)
    enabled: bool = True


Block = Annotated[IfBlock | HttpBlock | ScheduleBlock | WebhookBlock, Field(discriminator="type")]
TRIGGERS = ("schedule", "webhook")


class BlockResult(BaseModel):
    """What a block did last."""

    status: Literal["succeeded", "failed", "skipped"]
    at: datetime
    # an answer for the next cards, "yes" or "no" of an If, or what was received
    output: str | None = None
    error: str | None = None


class BlockOut(BaseModel):
    type: str
    # as it was saved, without the values of its headers
    config: dict
    result: BlockResult | None = None
    next_run_at: datetime | None = None  # of a schedule that is on
    # the last part of a webhook's address, /api/v1/hooks/{token}
    token: str | None = None
