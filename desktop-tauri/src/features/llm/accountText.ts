// What an account is and what a test of it found, in words.

import { accountIsNodeRun, type LlmAccount, type LlmProbeResult } from "../../api/types";

/** Why the account's key needs attention, and what fixes it. */
export function credentialNote(a: LlmAccount): string | null {
  const how = a.credential_fix === "sign_in_again" ? "Sign in again" : a.manageable ? "Update the key" : "Ask an admin to update the key";
  if (a.credential_status === "invalid") return `The provider rejected this key. ${how}.`;
  if (a.credential_status === "missing") return `No key is stored for this account. ${how}.`;
  return null;
}

export function accessText(a: LlmAccount): string {
  if (accountIsNodeRun(a)) {
    return a.api_access === "available"
      ? "Claude plan: ready"
      : a.api_access === "unavailable"
        ? "Claude plan: needs attention on the node"
        : "Claude plan: not tested yet";
  }
  if (a.auth_method === "oauth_subscription") {
    return a.api_access === "available" ? "Plan: ready" : a.api_access === "unavailable" ? "Plan: can't be used" : "Plan: not tested yet";
  }
  return a.api_access === "available"
    ? "API access: available"
    : a.api_access === "unavailable"
      ? "API access: unavailable"
      : "API access: not tested yet";
}

function rejectedMessage(a: LlmAccount): string {
  if (a.credential_fix === "sign_in_again") return `${a.provider_name} no longer accepts this sign-in. Disconnect the account, then connect it again.`;
  const how = a.manageable ? "Check that it was copied whole, or replace it with Update key." : "Ask an admin to replace it.";
  return `${a.provider_name} rejected this key. ${how}`;
}

export function probeMessage(a: LlmAccount, r: LlmProbeResult): string {
  const detail = r.detail ?? "";
  switch (r.status) {
    case "ready":
      if (accountIsNodeRun(a)) return detail ? `${detail}.` : "Ready.";
      return `Connected. ${r.models_available ?? 0} model(s) available${r.latency_ms != null ? ` (${r.latency_ms} ms)` : ""}.`;
    case "unauthorized":
      if (accountIsNodeRun(a)) return detail;
      // the key or sign-in is fine: a used-up balance, a plan without this right
      if (r.credential_rejected === false && detail) return detail;
      // the note says when a consumer plan is mistaken for API access
      return [rejectedMessage(a), r.subscription_note].filter(Boolean).join("\n\n");
    case "offline":
      return `Offline: ${detail}`;
    case "unknown":
      return detail;
    default:
      return `Error: ${detail}`;
  }
}
