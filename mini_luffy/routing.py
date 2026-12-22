"""Fast prompt-complexity routing (no extra LLM call, so routing adds no latency)."""

from .config import HEAVY_PROMPT_MIN_CHARS, HEAVY_TASK_PATTERN


def is_heavy_prompt(prompt):
    """True when a message deserves the smarter model chain.

    Short/casual/simple questions stay on the fast model. Heavy questions are
    longer messages, multi-line/multi-question prompts, or ones asking for code,
    math, analysis, explanation, design, translation, etc.
    """
    if not prompt:
        return False
    text = str(prompt).strip()
    if not text:
        return False
    if len(text) >= HEAVY_PROMPT_MIN_CHARS:
        return True
    if text.count("\n") >= 2 or text.count("?") >= 2:
        return True
    return bool(HEAVY_TASK_PATTERN.search(text))
