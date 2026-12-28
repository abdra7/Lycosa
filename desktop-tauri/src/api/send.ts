// Every call to the controller goes through here.

import { transport, type ApiCall } from "../ipc/transport";
import { isApiError } from "./errors";

const TRY_AGAIN_MS = 1_000;
const TRIES = 15;

/** The controller's own limit of requests for one computer, not a provider's. */
const minuteIsFull = (error: unknown) => isApiError(error, 429) && error.code === "rate_limited" && error.message === "Rate limit exceeded";

/** What the user does isn't lost because the page has asked too often: the
 * controller refused it before it looked at it, so sending it again can't do
 * it twice (F-38). What the page asks by itself comes again anyway. */
export async function send<T>(call: ApiCall): Promise<T> {
  for (let left = TRIES; ; left -= 1) {
    try {
      return await transport().invoke<T>("api_request", { call });
    } catch (error) {
      if (call.method === "GET" || left <= 1 || !minuteIsFull(error)) throw error;
      await new Promise((done) => setTimeout(done, TRY_AGAIN_MS));
    }
  }
}
