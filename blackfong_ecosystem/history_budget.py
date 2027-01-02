"""Provider-independent, conservative history budgeting (not exact tokenization)."""

# Old messages sent with an ordinary chat turn. This laptop reads about 14 tokens a second when the model
# has lost the conversation, so 4096 took up to 3 minutes. Older statements still arrive through recall.
CHAT_HISTORY_TOKENS = 1500
# How many old messages leave a long conversation at once.
HISTORY_BLOCK = 8


def estimated_tokens(text: str) -> int:
    return (len(str(text).encode("utf-8")) + 2) // 3 + 8


def recent_history(messages: list[dict], budget: int, *, block: int = 1) -> list[dict]:
    """Keep a chronological suffix without truncating messages or skipping corrections.

    Stop at the first oversized message rather than selecting older facts around
    a newer correction that no longer fits. Never retain an orphan assistant turn.

    ``block`` drops old messages that many at a time. A start that moves every turn makes a local
    model read the whole conversation again every turn; a block moves it once in a while.
    """
    selected = []
    remaining = max(0, budget)
    for message in reversed(messages):
        cost = estimated_tokens(message.get("text", ""))
        if cost > remaining:
            break
        selected.append(message)
        remaining -= cost
    selected.reverse()
    dropped = len(messages) - len(selected)
    if block > 1 and selected and dropped % block:
        selected = selected[min(block - dropped % block, len(selected) - 1):]
    while selected and selected[0].get("role") == "assistant":
        selected.pop(0)
    return selected
