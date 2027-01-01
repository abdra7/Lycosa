import type { QueryClient } from "@tanstack/react-query";

import { cliApi, DEFAULT_CLI_SETTINGS } from "../../api/cli";
import { api } from "../../api/client";
import { routeFor } from "../../api/types";

/** A new session of the CLI with the user's usual model. */
export async function newSession(queries: QueryClient, workspace: string, name: string) {
  const routing = await queries.fetchQuery({ queryKey: ["llm", "routing"], queryFn: api.getLlmRouting, staleTime: 30_000 });
  const usual = ["personal", "deployment"].some((scope) => routeFor(routing, "default", scope)?.chain.length);
  return cliApi.createSession(workspace, name, { ...DEFAULT_CLI_SETTINGS, route: usual ? "default" : null });
}
