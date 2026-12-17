import json
import math
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

BASE_URL = "http://127.0.0.1:28108"

key_file = (
    Path.home()
    / ".config/capstone-lab/.cp1-litellm.env"
)

virtual_key = key_file.read_text().strip().split("=", 1)[1]

assert virtual_key, "Virtual key missing"


def post(path, payload):
    req = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {virtual_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    started = time.perf_counter()

    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            result = json.loads(response.read())
            elapsed = time.perf_counter() - started

            return response.status, result, elapsed

    except urllib.error.HTTPError as exc:
        print(f"FAIL: {path} returned HTTP {exc.code}")

        try:
            error = json.loads(exc.read()).get("error", {})
            if isinstance(error, dict):
                print("Error type:", error.get("type"))
                print("Error code:", error.get("code"))
        except (ValueError, AttributeError):
            pass

        raise SystemExit(1) from None


print()
print("========================================")
print("CP1.6 - LITELLM INFERENCE VERIFICATION")
print("========================================")
print(datetime.now(timezone.utc).isoformat())


# 1. Local embedding through LiteLLM

print()
print("===== LOCAL EMBEDDING VIA LITELLM =====")

status, result, elapsed = post(
    "/v1/embeddings",
    {
        "model": "embed",
        "input": "Khách hàng yêu cầu tra cứu đơn hàng.",
        "encoding_format": "float",
    },
)

assert status == 200
assert len(result["data"]) == 1

vector = result["data"][0]["embedding"]

assert len(vector) == 384
assert all(math.isfinite(x) for x in vector)

norm = math.sqrt(sum(x * x for x in vector))

assert norm > 0

print("HTTP status:", status)
print("Response model:", result.get("model"))
print("Embedding dimensions:", len(vector))
print("Vector norm:", round(norm, 6))
print("Latency seconds:", round(elapsed, 4))
print("Usage:", result.get("usage"))
print("Request ID:", result.get("id"))

print("PASS: Local embedding via LiteLLM")
print("PASS: 384 finite embedding dimensions")


# 2. Gemini chat completion through LiteLLM

print()
print("===== GEMINI CHAT VIA LITELLM =====")

status, result, elapsed = post(
    "/v1/chat/completions",
    {
        "model": "llm",
        "messages": [
            {
                "role": "user",
                "content": (
                    "PostgreSQL là gì? "
                    "Trả lời bằng tiếng Việt trong một câu ngắn."
                ),
            }
        ],
        "max_tokens": 256,
    },
)

assert status == 200
assert result.get("choices")

choice = result["choices"][0]
content = choice["message"].get("content")

assert isinstance(content, str)
assert content.strip()

print("HTTP status:", status)
print("Response model:", result.get("model"))
print("Response:", content)
print("Finish reason:", choice.get("finish_reason"))
print("Latency seconds:", round(elapsed, 4))
print("Usage:", result.get("usage"))
print("Request ID:", result.get("id"))

print("PASS: Gemini chat completion via LiteLLM")


# 3. Gemini function calling through LiteLLM

print()
print("===== GEMINI FUNCTION CALLING VIA LITELLM =====")

status, result, elapsed = post(
    "/v1/chat/completions",
    {
        "model": "llm",
        "messages": [
            {
                "role": "system",
                "content": (
                    "Use the provided tool when the user "
                    "requests customer information."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Tra cứu thông tin khách hàng có mã C001."
                ),
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_customer",
                    "description": (
                        "Retrieve customer information by ID."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "customer_id": {
                                "type": "string"
                            }
                        },
                        "required": ["customer_id"],
                    },
                },
            }
        ],
        "tool_choice": "auto",
        "max_tokens": 512,
    },
)

assert status == 200
assert result.get("choices")

choice = result["choices"][0]
message = choice["message"]

tool_calls = message.get("tool_calls") or []

assert tool_calls, "No tool call returned"

matched = False

for call in tool_calls:
    function = call["function"]
    arguments = json.loads(function["arguments"])

    print("Tool name:", function["name"])
    print("Tool arguments:", arguments)

    if (
        function["name"] == "get_customer"
        and arguments.get("customer_id") == "C001"
    ):
        matched = True

assert matched, "Expected tool call not returned"

print("HTTP status:", status)
print("Finish reason:", choice.get("finish_reason"))
print("Latency seconds:", round(elapsed, 4))
print("Usage:", result.get("usage"))
print("Request ID:", result.get("id"))

print("PASS: Gemini function calling via LiteLLM")
print("PASS: Correct function name and arguments")

print()
print("===== LITELLM INFERENCE VERIFICATION PASSED =====")
