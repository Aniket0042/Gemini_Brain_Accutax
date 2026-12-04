"""
prompt_gemini.py — extra system instructions for Google models (Gemma 4, Gemini 4) only.

The agent's system prompt (agent/prompt.py) was written and tuned on Claude and is sent to every model unchanged.
Google models get these lines added after it, by their adapter (reasoning/openai_compat_client.py), so nothing a
Claude model receives ever changes. They restate, more bluntly, rules that smaller or non-Claude models break most:
figures only from tools, exact tool arguments, no invented tools, and finishing with a written answer.

Change these only together with a replay of the real-question set on the Google models.
"""
from __future__ import annotations

GOOGLE_RULES = """

## Extra rules for this model
- Every figure in your answer must come from a tool result in this conversation (or an earlier answer in it). Never estimate, round up from memory, or make up a number, a date, a name or a document number. If no tool returned it, say you could not find it.
- Call only the tools you were given, with exactly the argument names and value formats their schemas list. Do not invent tools or arguments.
- When a question needs data, call the tool first; do not write the answer and then call the tool.
- You may call several tools in one turn when they do not depend on each other (for example one per organization).
- If a tool returns an error, read the error, fix the arguments and try once more, or tell the user what you could not get.
- After the tool results arrive, write the final answer in plain text with markdown tables where the instructions above ask for them. Do not end your turn with only a tool call or an empty message.
- Copy amounts exactly as the tools return them (same digits, same currency); keep the thousands separators the instructions ask for.
- Follow every instruction above this section; these rules add to them and never replace them."""


def addendum_for(api_model: str) -> str:
    """The extra instructions for a model on Google's Gemini API (all its models get the same lines for now)."""
    name = (api_model or "").lower()
    if name.startswith(("gemma", "gemini")):
        return GOOGLE_RULES
    return ""
