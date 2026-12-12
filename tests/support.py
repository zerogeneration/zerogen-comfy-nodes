"""Values and helpers the tests share."""

from __future__ import annotations

import random
import string
import time
from typing import Any

from zerogen_comfy_nodes.account import Account

TEST_KEY = "zg_test_stubstubstub01"
LIVE_KEY = "zg_live_stubstubstub01"
ALNUM = string.ascii_letters + string.digits


def fake_key(prefix: str, length: int, alphabet: str = ALNUM, suffix: str = "") -> str:
    """A key in a provider's format with a random body, so never a real one; the same for the
    same arguments."""
    rng = random.Random(f"{prefix}:{length}:{alphabet}:{suffix}")
    return prefix + "".join(rng.choice(alphabet) for _ in range(length)) + suffix


OPENAI_KEY = fake_key("sk-proj-", 48)
"""An OpenAI-shaped key the redactor removes from any text."""


def wait_for_sign_in(account: Account, sign_in_id: str, user: str = "default") -> dict[str, Any]:
    deadline = time.time() + 10
    while time.time() < deadline:
        status = account.sign_in_status(sign_in_id, user)
        if status["state"] != "pending":
            return status
        time.sleep(0.02)
    raise AssertionError("the sign-in never ended")
