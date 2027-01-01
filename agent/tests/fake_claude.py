"""Stand-in for the Claude Code CLI in tests: FAKE_CLAUDE_MODE picks the
behavior, FAKE_CLAUDE_RECORD (a path) receives argv, cwd, stdin and env."""

import json
import os
import sys
import time

MODE = os.environ.get("FAKE_CLAUDE_MODE", "ok")
RECORD = os.environ.get("FAKE_CLAUDE_RECORD")


def emit(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


LEVELS = ["low", "medium", "high", "xhigh", "max"]


def control(args: list[str]) -> None:
    """The answer to `initialize`, as Claude Code 2.1.358 gives it (shortened)."""
    request = json.loads(sys.stdin.readline())
    if request.get("type") == "user":
        said = request["message"]["content"]
        emit({"type": "system", "subtype": "init", "slash_commands": ["usage", "context"]})
        text = "Current session: 27% used (owner@example.com)" if said == "/usage" else "?"
        emit({"type": "result", "subtype": "success", "num_turns": 0, "result": text})
        return
    if RECORD:
        with open(RECORD, "w", encoding="utf-8") as fh:
            json.dump({"argv": args, "request": request}, fh)
    if MODE == "hang":
        time.sleep(30)
    if MODE == "no_result":
        return
    model = {"supportsEffort": True, "supportedEffortLevels": LEVELS}
    emit({"type": "system", "subtype": "ui_invalidate"})
    emit(
        {
            "type": "control_response",
            "response": {
                "subtype": "success",
                "request_id": request["request_id"],
                "response": {
                    "models": [
                        {"value": "default", "resolvedModel": "claude-opus-5-6", **model},
                        {"value": "opus", "resolvedModel": "claude-opus-5-6", **model},
                        {
                            "value": "fable",
                            "resolvedModel": "claude-fable-5-2",
                            "description": "Fable 5.2 · Requires usage credits",
                            "supportsEffort": True,
                            "supportedEffortLevels": [*LEVELS, "--evil"],
                        },
                        {"value": "haiku", "resolvedModel": "claude-haiku-4-5"},
                        {"value": "--dangerous", "resolvedModel": "x"},
                        "not a model",
                    ],
                    "commands": [
                        {"name": "usage", "description": "Show plan limits", "argumentHint": ""},
                        {"name": "context", "description": "Show context", "argumentHint": ""},
                    ]
                    if MODE != "no_commands"
                    else [],
                    "account": {"email": "owner@example.com", "organization": "org-secret"},
                },
            },
        }
    )


def main() -> None:
    args = sys.argv[1:]
    if args == ["--version"]:
        print("2.1.300 (Claude Code)")
        return
    if args[:2] == ["auth", "status"]:
        signed_in = MODE != "signed_out"
        print(
            json.dumps(
                {
                    "loggedIn": signed_in,
                    "authMethod": "claude.ai" if signed_in else None,
                    "email": "owner@example.com",
                    "orgId": "org-secret",
                    "subscriptionType": "pro" if signed_in else None,
                }
            )
        )
        return
    if "--input-format" in args and "--system-prompt-file" not in args:
        control(args)
        return
    prompt = sys.stdin.read()
    if RECORD:
        with open(RECORD, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "argv": args,
                    "cwd": os.getcwd(),
                    "cwd_entries": sorted(os.listdir(os.getcwd())),
                    "stdin": prompt,
                    "api_key_in_env": "ANTHROPIC_API_KEY" in os.environ,
                    "effort_in_env": "CLAUDE_CODE_EFFORT_LEVEL" in os.environ,
                    "short_cache": os.environ.get("FORCE_PROMPT_CACHING_5M"),
                    "system_prompt": open(
                        args[args.index("--system-prompt-file") + 1], encoding="utf-8"
                    ).read(),
                },
                fh,
            )
    emit({"type": "system", "subtype": "init", "model": "claude-test-5", "cwd": os.getcwd()})
    if MODE == "hang":
        time.sleep(30)
        return
    if MODE == "slow":
        time.sleep(1.5)
    if MODE == "no_result":
        return
    if MODE == "big":
        emit(
            {"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "x" * 3000}}}
        )
    if MODE == "not_signed_in":
        emit(
            {
                "type": "result",
                "subtype": "success",
                "is_error": True,
                "result": "Not logged in · Please run /login",
            }
        )
        return
    if MODE == "refuses_marks" and "cache_control" in prompt:
        emit(
            {
                "type": "result",
                "subtype": "success",
                "is_error": True,
                "api_error_status": 400,
                "result": "API Error: 400 a ttl='1h' cache_control block must not come after …",
            }
        )
        return
    if MODE == "usage_limit":
        emit(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "api_error_status": 429,
                "result": "Claude AI usage limit reached",
            }
        )
        return
    for piece in ("Hel", "lo"):
        emit(
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": piece},
                },
            }
        )
    emit(
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": "allowed",
                "unifiedWindows": {"five_hour": {"utilization": 0.07, "resetsAt": 1792068000}},
                "email": "should-not-leak@example.com",
            },
        }
    )
    emit(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "Hello",
            "stop_reason": "end_turn",
            "usage": {
                "input_tokens": 2,
                "cache_creation_input_tokens": 700,
                "cache_read_input_tokens": 10,
                "output_tokens": 4,
            },
            "total_cost_usd": 0.0123,
            "modelUsage": {"claude-test-5": {"inputTokens": 2}},
        }
    )


if __name__ == "__main__":
    main()
