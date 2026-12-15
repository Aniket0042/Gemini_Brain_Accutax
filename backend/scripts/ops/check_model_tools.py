"""
check_model_tools.py - One Bedrock Converse call with a tool, to see whether a model can answer for the agent.

The agent needs three things from a picker model: Converse works for the id, the model calls a tool, and it
answers from the tool result. This script checks each, then tries a cache point (prompt caching). It sends no
customer data: the question and the tool result are made up.

Run on the VM from the backend folder (uses the app's .env region and AWS credentials):

    python scripts/ops/check_model_tools.py in.openai.gpt-5.6-luna
    python scripts/ops/check_model_tools.py google.gemma-3-27b-it
    python scripts/ops/check_model_tools.py google.gemma-4-31b --region us-east-1
    python scripts/ops/check_model_tools.py gemini-api/gemma-4-26b-a4b-it     # Google's Gemini API (GEMINI_API_KEY)

"gemini-api/..." ids go through the agent's own OpenAI-style adapter (reasoning/openai_compat_client.py), so the
check covers the same conversion the agent uses, including the Gemini-only prompt lines.

Exit code 0 = the model can be offered (after the replay set); 1 = it cannot.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

TOOL = {
    "toolSpec": {
        "name": "get_revenue",
        "description": "Total revenue in AED for one calendar year.",
        "inputSchema": {"json": {
            "type": "object",
            "properties": {"year": {"type": "integer", "description": "Calendar year, e.g. 2025"}},
            "required": ["year"],
        }},
    }
}
SYSTEM = "You answer accounting questions. Always use the tools for figures; never guess a number."
QUESTION = "What was our revenue in 2025?"
FIGURE = "1,234,567.89"


def _client(region: str):
    import boto3
    from botocore.config import Config
    if not region:
        from gemini_brain.config.settings import settings
        region = settings.bedrock_region
    print(f"region: {region}")
    return boto3.client("bedrock-runtime", region_name=region,
                        config=Config(read_timeout=60, retries={"max_attempts": 1}))


class _GoogleClient:
    """Converse-shaped calls through the agent's OpenAI-style adapter."""

    def converse(self, modelId, system, messages, toolConfig, inferenceConfig):
        from gemini_brain.reasoning.openai_compat_client import OpenAICompatAdapter
        return OpenAICompatAdapter(modelId, label="check").converse_with_tools(
            system, messages, toolConfig["tools"], max_tokens=inferenceConfig["maxTokens"], purpose="check")


def _call(client, model_id: str, messages, system, tools):
    started = time.time()
    resp = client.converse(modelId=model_id, system=system, messages=messages,
                           toolConfig={"tools": tools}, inferenceConfig={"maxTokens": 400})
    return resp, int((time.time() - started) * 1000)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model_id")
    parser.add_argument("--region", default="", help="Bedrock region; default BEDROCK_REGION from .env")
    args = parser.parse_args()
    client = _GoogleClient() if args.model_id.startswith(("gemini-api/", "openrouter/")) else _client(args.region)
    messages = [{"role": "user", "content": [{"text": QUESTION}]}]

    # 1. Converse with a tool: the model should ask for get_revenue(year=2025).
    try:
        resp, ms = _call(client, args.model_id, messages, [{"text": SYSTEM}], [TOOL])
    except Exception as e:
        print(f"FAIL converse: {e}")
        return 1
    out = resp["output"]["message"]
    use = next((b["toolUse"] for b in out["content"] if "toolUse" in b), None)
    print(f"1. tool call ({ms} ms, stop={resp.get('stopReason')}): {json.dumps(use) if use else 'none'}")
    if not use:
        print("FAIL: the model answered without calling the tool")
        return 1

    # 2. Send the tool result: the answer should carry the figure.
    messages += [out, {"role": "user", "content": [{"toolResult": {
        "toolUseId": use["toolUseId"], "content": [{"json": {"year": 2025, "revenue_aed": FIGURE}}]}}]}]
    try:
        resp, ms = _call(client, args.model_id, messages, [{"text": SYSTEM}], [TOOL])
    except Exception as e:
        print(f"FAIL tool result: {e}")
        return 1
    text = " ".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip()
    print(f"2. answer ({ms} ms): {text[:300]}")
    print(f"   usage: {resp.get('usage')}")
    ok = FIGURE.replace(",", "") in text.replace(",", "")
    print("   figure in answer: " + ("yes" if ok else "NO"))

    # 3. Prompt caching (only informs the cache flag in agent/models.py; not required).
    if isinstance(client, _GoogleClient):
        print("3. cache point: not used for Google models")
        print("PASS" if ok else "FAIL")
        return 0 if ok else 1
    try:
        _call(client, args.model_id, messages[:1], [{"text": SYSTEM}, {"cachePoint": {"type": "default"}}], [TOOL])
        print("3. cache point: accepted")
    except Exception as e:
        print(f"3. cache point: refused ({str(e)[:160]})")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
