"""Static provider descriptions: endpoints, auth methods, API-level capabilities."""

import enum
import re
from dataclasses import dataclass, field

from app.llm.types import LLMCapabilities


class ProviderKind(enum.StrEnum):
    CLOUD = "cloud"
    AGGREGATOR = "aggregator"
    LOCAL = "local"
    COMPATIBLE = "compatible"  # any OpenAI-compatible endpoint the user points at
    # runs on a Lycosa node under the node owner's own sign-in (ADR-032)
    NODE = "node"


class AuthMethod(enum.StrEnum):
    API_KEY = "api_key"
    OAUTH_PKCE = "oauth_pkce"  # official OAuth flow that yields an API key
    NONE = "none"  # local runtimes without authentication
    # the node's own sign-in (e.g. Claude Code's); Lycosa holds no credential
    NODE_SIGN_IN = "node_sign_in"
    # an official, provider-documented subscription sign-in for third-party
    # apps (e.g. OpenAI's Sign in with ChatGPT): Lycosa stores the OAuth
    # token bundle in the vault and refreshes it (ADR-045)
    OAUTH_SUBSCRIPTION = "oauth_subscription"


class ProviderGroup(enum.StrEnum):
    """Where the desktop Providers screen lists a provider."""

    CLOUD = "cloud"  # hosted APIs and gateways, billed by the provider
    NETWORK = "network"  # runtimes on this computer or the local network
    PLANS = "plans"  # subscription plans used with their own key or sign-in


class Billing(enum.StrEnum):
    """Who pays for a call and how it is signed in (Sprint 17 Phase E)."""

    API_KEY = "api_key"  # the provider bills the key's owner per use
    PLAN_KEY = "plan_key"  # a key that draws on the person's subscription plan
    PLAN_SIGN_IN = "plan_sign_in"  # a subscription sign-in, no key
    LOCAL = "local"  # a runtime on this computer: no bill from anyone
    OWN_ENDPOINT = "own_endpoint"  # an endpoint the operator runs or chose


BILLING_LABELS = {
    Billing.API_KEY: "API key, billed by the provider",
    Billing.PLAN_KEY: "Plan key (your subscription)",
    Billing.PLAN_SIGN_IN: "Plan sign-in (your subscription)",
    Billing.LOCAL: "Runs on your computer",
    Billing.OWN_ENDPOINT: "Your own endpoint",
}
FREE_MAY_TRAIN_LABEL = "Free, may train on your data"


class BaseUrlMode(enum.StrEnum):
    FIXED = "fixed"  # the provider's official endpoint only
    OFFICIAL_CHOICE = "official_choice"  # one of the documented regional endpoints
    USER = "user"  # operator-supplied URL, subject to the network policy


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    display_name: str
    kind: ProviderKind
    default_base_url: str
    base_url_mode: BaseUrlMode
    auth_methods: tuple[AuthMethod, ...]
    capabilities: LLMCapabilities
    docs_url: str
    official_base_urls: tuple[str, ...] = ()  # documented choices, for display
    official_base_url_patterns: tuple[str, ...] = ()  # regexes for OFFICIAL_CHOICE
    subscription_note: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)
    # --- catalog metadata (config/llm_providers.yml, Sprint 17 Phase D) ---
    group: ProviderGroup = ProviderGroup.CLOUD
    key_url: str | None = None  # the provider's own page for creating a key
    # what the provider does with your prompts, where it matters (e.g. a free
    # tier that may train on them), and the page that says so
    data_notice: str | None = None
    data_source: str | None = None
    # the provider's terms allow this plan for one person only (e.g. "for
    # interactive use in coding tools, not backend services")
    plan_personal: bool = False
    stream_usage: bool = False  # stream_options.include_usage is documented
    forwards: bool = False  # a router: it runs here, its models can answer elsewhere
    verified_sources: tuple[str, ...] = ()
    verified_date: str | None = None  # ISO date the endpoint was checked

    @property
    def credential_required(self) -> bool:
        return not {AuthMethod.NONE, AuthMethod.NODE_SIGN_IN} & set(self.auth_methods)

    @property
    def personal_only(self) -> bool:
        """A person's own plan: it may serve only its owner, never a deployment."""
        return (
            self.node_bound
            or self.plan_personal
            or AuthMethod.OAUTH_SUBSCRIPTION in self.auth_methods
        )

    @property
    def billing(self) -> Billing:
        if self.kind == ProviderKind.NODE or AuthMethod.OAUTH_SUBSCRIPTION in self.auth_methods:
            return Billing.PLAN_SIGN_IN
        if self.group == ProviderGroup.PLANS:
            return Billing.PLAN_KEY
        if self.kind == ProviderKind.LOCAL:
            return Billing.LOCAL
        if self.kind == ProviderKind.COMPATIBLE:
            return Billing.OWN_ENDPOINT
        return Billing.API_KEY

    @property
    def free_may_train(self) -> bool:
        """Free use (a free tier or free models) may train on prompts."""
        return self.data_notice is not None

    @property
    def node_bound(self) -> bool:
        """Runs on a Lycosa node; accounts are personal and bound to one node."""
        return self.kind == ProviderKind.NODE

    @property
    def allow_http(self) -> bool:
        """Plain HTTP only for runtimes that typically live on the LAN."""
        return self.kind in (ProviderKind.LOCAL, ProviderKind.COMPATIBLE, ProviderKind.NODE)

    def accepts_official_base_url(self, url: str) -> bool:
        return any(re.fullmatch(p, url) for p in self.official_base_url_patterns)
