"""API shapes for /api/v1/llm. Credentials are write-only: no response model
has a field that could carry one."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.llm.types import (
    Effort,
    FinishReason,
    LLMCapabilities,
    Message,
    ResponseFormat,
    ToolCall,
    ToolChoice,
    ToolSpec,
    Usage,
)

PURPOSE_PATTERN = r"^(default|coding|reasoning|vision|cheap|private|offline)$"
LABEL_PATTERN = r"^[\w][\w .@()+-]{0,99}$"


class ProviderOut(BaseModel):
    id: str
    display_name: str
    kind: str
    auth_methods: list[str]
    credential_required: bool
    base_url_mode: str
    default_base_url: str
    official_base_urls: list[str]
    capabilities: LLMCapabilities
    docs_url: str
    subscription_note: str | None
    notes: list[str]
    # catalog metadata (Sprint 17 Phase D); additive, so old clients ignore it
    group: str = "cloud"
    key_url: str | None = None
    data_notice: str | None = None
    data_source: str | None = None
    personal_only: bool = False
    verified_sources: list[str] = Field(default_factory=list)
    verified_date: str | None = None
    # billing and sign-in label (Sprint 17 Phase E)
    billing: str = "api_key"
    billing_label: str = ""
    free_may_train: bool = False
    free_may_train_label: str | None = None


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=40)
    label: str = Field(pattern=LABEL_PATTERN)
    scope: Literal["personal", "deployment"] = "personal"
    base_url: str | None = Field(default=None, max_length=255)
    api_key: SecretStr | None = None
    # node-run providers (claude_subscription): the node whose sign-in runs it
    node_id: uuid.UUID | None = None


class AccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, pattern=LABEL_PATTERN)
    status: Literal["active", "disabled"] | None = None
    base_url: str | None = Field(default=None, max_length=255)
    api_key: SecretStr | None = None


class AccountOut(BaseModel):
    id: uuid.UUID
    provider: str
    provider_name: str
    label: str
    scope: Literal["personal", "deployment"]
    owner_user_id: uuid.UUID | None
    mine: bool
    usable: bool
    manageable: bool
    auth_method: str
    base_url: str
    is_local: bool
    status: str
    api_access: Literal["available", "unavailable", "unknown"]
    credential_configured: bool
    last_tested_at: datetime | None
    last_test_status: str | None
    last_test_detail: str | None
    node_id: uuid.UUID | None = None
    node_name: str | None = None
    # Sprint 17 Phase E: who pays, whether the credential works, and the one
    # action that fixes it ("update_key" or "sign_in_again")
    billing: str = "api_key"
    billing_label: str = ""
    credential_status: Literal["ok", "invalid", "missing", "untested", "not_needed"] = "untested"
    credential_fix: Literal["update_key", "sign_in_again"] | None = None
    created_at: datetime
    updated_at: datetime


class PlanWindowOut(BaseModel):
    utilization: float | None
    resets_at: int | None


class ClaudeNodeOut(BaseModel):
    """A node offering the Claude subscription runtime, as its agent reports
    it for the calling user. Never carries the Claude account's identity."""

    node_id: uuid.UUID
    node_name: str
    node_status: str
    reachable: bool
    installed: bool = False
    version: str | None = None
    signed_in: bool = False
    auth_method: Literal["subscription", "api_key", "other", "none"] = "none"
    plan: str | None = None
    owner_matches: bool = False
    plan_usage: dict[str, PlanWindowOut] = {}
    detail: str = ""


class AccountProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # optional: send a minimal prompt to this model (may incur a tiny charge)
    model: str | None = Field(default=None, min_length=1, max_length=200)


class AccountProbeOut(BaseModel):
    status: Literal["ready", "offline", "unauthorized", "error", "unknown"]
    detail: str
    latency_ms: int | None
    models_available: int | None
    # False: "unauthorized" is about the plan, the balance or a permission
    credential_rejected: bool = False
    api_access: Literal["available", "unavailable", "unknown"]
    subscription_note: str | None


class ModelOut(BaseModel):
    ref: str
    provider: str
    id: str
    account_id: uuid.UUID
    account_label: str
    display_name: str | None
    context_window: int | None
    max_output_tokens: int | None
    capabilities: LLMCapabilities
    effort_levels: list[Effort] = []  # how much it can be told to think


class CommandSaid(BaseModel):
    text: str


class ModelListOut(BaseModel):
    models: list[ModelOut]
    errors: list[dict[str, str]] = []  # per-account discovery failures (public messages)


class HealthOut(BaseModel):
    account_id: uuid.UUID
    provider: str
    status: Literal["ready", "offline", "unauthorized", "error", "unknown"]
    detail: str
    latency_ms: int | None
    models_available: int | None
    checked_at: datetime


class RouteEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: uuid.UUID
    model: str = Field(min_length=1, max_length=200)


class RoutingPolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["personal", "deployment"] = "personal"
    chain: list[RouteEntry] = Field(min_length=1, max_length=5)


class RoutingPolicyOut(BaseModel):
    purpose: str
    scope: Literal["personal", "deployment"]
    chain: list[RouteEntry]
    updated_at: datetime


class RoutingOverviewOut(BaseModel):
    purposes: list[str]
    personal: list[RoutingPolicyOut]
    deployment: list[RoutingPolicyOut]


class LLMTarget(BaseModel):
    """Either an explicit account+model, or a routing purpose."""

    model_config = ConfigDict(extra="forbid")

    account_id: uuid.UUID | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    purpose: str | None = Field(default=None, pattern=PURPOSE_PATTERN)

    @model_validator(mode="after")
    def _one_target(self) -> "LLMTarget":
        explicit = self.account_id is not None or self.model is not None
        if explicit and self.purpose is not None:
            raise ValueError("give account_id+model or purpose, not both")
        if explicit and (self.account_id is None or self.model is None):
            raise ValueError("account_id and model go together")
        return self


class ChatRequest(LLMTarget):
    messages: list[Message] = Field(min_length=1, max_length=500)
    system: str | None = Field(default=None, max_length=400_000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200_000)
    stop: list[str] = Field(default_factory=list, max_length=4)
    tools: list[ToolSpec] = Field(default_factory=list, max_length=128)
    tool_choice: ToolChoice | None = None
    parallel_tool_calls: bool | None = None
    response_format: ResponseFormat | None = None
    reasoning_effort: Effort | None = None
    stream: bool = False


class PromptCheckRequest(LLMTarget):
    prompt: str = Field(min_length=1, max_length=20_000)
    max_tokens: int = Field(default=256, ge=1, le=4096)


class ChatResponse(BaseModel):
    content: str
    reasoning: str | None
    tool_calls: list[ToolCall]
    finish_reason: FinishReason
    provider: str
    model: str
    account_id: uuid.UUID
    usage: Usage
    latency_ms: int
    attempts: int
    fallback_index: int
    estimated_cost: float | None
    cost_source: str | None


class UsageOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    created_at: datetime
    request_id: str
    user_id: uuid.UUID | None
    account_id: uuid.UUID | None
    provider: str
    model: str
    purpose: str | None
    task_id: uuid.UUID | None
    status: str
    error_code: str | None
    attempts: int
    fallback_index: int
    stream: bool
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    tokens_estimated: bool
    latency_ms: int
    estimated_cost: float | None
    cost_source: str | None
    currency: str | None


# where a cost comes from: the provider's bill, the user's own price, the public
# price (also inside a plan), the user's own computer, or nowhere (ADR-079)
CostKind = Literal["reported", "own", "list", "plan", "local", "unknown"]


class UsageSums(BaseModel):
    requests: int
    tokens: int
    estimated_tokens: int  # of them, counted by Lycosa from the text (ADR-066)
    priced_tokens: int  # of them, the ones that `cost` is for
    cost: float | None  # US dollars; None: unknown, never 0
    kind: CostKind  # where most of its cost comes from


class UsageTotals(UsageSums):
    failed: int
    stopped: int
    uncounted: int  # requests whose provider gave no count
    input: int
    output: int
    input_since: int  # the input since `details_since`, which `cached` is a part of
    cached: int
    reasoning: int
    billed: float | None  # what the providers themselves reported
    billed_by: list[str]


class UsageProvider(UsageSums):
    provider: str
    name: str


class UsageModel(UsageProvider):
    model: str


class UsageDayProvider(BaseModel):
    provider: str
    tokens: int
    cost: float | None


class UsageDay(UsageSums):
    day: date
    providers: list[UsageDayProvider]


class UsageSummary(BaseModel):
    days: int
    time_zone: str  # "UTC" when the one that was asked for isn't known
    first_day: date
    last_day: date
    totals: UsageTotals
    providers: list[UsageProvider]
    models: list[UsageModel]
    by_day: list[UsageDay]
    sources: dict[CostKind, int]  # tokens
    other_currencies: dict[str, float]  # own prices that aren't in dollars
    details_since: date | None  # cached and reasoning tokens are counted from here
    prices_checked: date | None


class OAuthStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # loopback URL the desktop app listens on; omit for copy-the-code mode
    callback_url: str | None = Field(default=None, max_length=200)


class OAuthStartOut(BaseModel):
    authorization_url: str
    flow: str  # opaque, sealed, user-bound, short-lived
    expires_in: int


class ChatGPTStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # the desktop's loopback listener: http://127.0.0.1:<port>/auth/callback
    callback_url: str = Field(min_length=1, max_length=200)


class ChatGPTCompleteIn(BaseModel):
    """The loopback callback's query parameters, relayed by the desktop."""

    model_config = ConfigDict(extra="forbid")

    flow: str = Field(min_length=1, max_length=4000)
    code: str = Field(min_length=1, max_length=4096)
    state: str = Field(min_length=1, max_length=200)
    client_id: str | None = Field(default=None, max_length=200)
    label: str = Field(default="ChatGPT plan", pattern=LABEL_PATTERN)


class OAuthCompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow: str = Field(min_length=1, max_length=2000)
    code: str = Field(min_length=1, max_length=2000)
    label: str = Field(default="OpenRouter", pattern=LABEL_PATTERN)
    scope: Literal["personal", "deployment"] = "personal"


def account_out(
    account: Any,
    *,
    mine: bool,
    usable: bool,
    manageable: bool,
    has_key: bool,
    node_name: str | None = None,
) -> AccountOut:
    from app.llm import catalog
    from app.llm.accounts import (
        KEY_REJECTED,
        account_billing,
        credential_fix,
        credential_status,
    )

    billing, billing_label = account_billing(account)
    return AccountOut(
        id=account.id,
        provider=account.provider,
        provider_name=catalog.spec(account.provider).display_name
        if catalog.known(account.provider)
        else account.provider,
        label=account.label,
        scope="deployment" if account.owner_user_id is None else "personal",
        owner_user_id=account.owner_user_id,
        mine=mine,
        usable=usable,
        manageable=manageable,
        auth_method=account.auth_method,
        base_url=account.base_url,
        is_local=account.is_local,
        status=account.status,
        api_access=account.api_access,
        credential_configured=has_key,
        last_tested_at=account.last_tested_at,
        # "rejected" is stored to tell a bad key from a missing permission;
        # the API keeps its old value and credential_status carries the rest
        last_test_status="unauthorized"
        if account.last_test_status == KEY_REJECTED
        else account.last_test_status,
        last_test_detail=account.last_test_detail,
        node_id=account.node_id,
        node_name=node_name,
        billing=billing,
        billing_label=billing_label,
        credential_status=credential_status(account, has_key),
        credential_fix=credential_fix(account),
        created_at=account.created_at,
        updated_at=account.updated_at,
    )
