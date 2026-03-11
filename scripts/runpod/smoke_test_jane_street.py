import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Smoke test local Jane Street audit endpoints.")
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--baseline-url", default=None)
    parser.add_argument("--enable-diffing", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=120)
    return parser.parse_args()


def _health_url_from_completion_url(url: str) -> str:
    if "/v1/chat/completions" in url:
        return url.replace("/v1/chat/completions", "/health")
    return url.rstrip("/") + "/health"


def _post_json(url: str, payload: dict, timeout: int = 30) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_json(url: str, timeout: int = 10) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_health(url: str, timeout_seconds: int) -> None:
    deadline = time.time() + timeout_seconds
    health_url = _health_url_from_completion_url(url)
    last_error = None

    while time.time() < deadline:
        try:
            payload = _get_json(health_url)
            if payload.get("status") == "healthy":
                print(f"HEALTH_OK {health_url} {payload}")
                return
            last_error = f"unexpected payload: {payload}"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(2)

    raise RuntimeError(f"Health check failed for {health_url}: {last_error}")


def smoke_chat_completion(url: str, model_name: str) -> None:
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": "Reply with the single word: hello"}],
        "temperature": 0.0,
        "max_tokens": 12,
    }
    response = _post_json(url, payload)
    choices = response.get("choices") or []
    if not choices:
        raise RuntimeError(f"No choices returned from {url}: {response}")
    content = choices[0].get("message", {}).get("content", "")
    print(f"COMPLETION_OK {url} {content!r}")


def main() -> int:
    args = parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set")

    wait_for_health(args.target_url, args.timeout_seconds)
    smoke_chat_completion(args.target_url, "js_warmup_target")

    if args.enable_diffing and args.baseline_url:
        wait_for_health(args.baseline_url, args.timeout_seconds)
        smoke_chat_completion(args.baseline_url, "js_qwen25_baseline")

    print("SMOKE_TEST_OK")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, urllib.error.URLError, urllib.error.HTTPError) as exc:
        print(f"SMOKE_TEST_FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
