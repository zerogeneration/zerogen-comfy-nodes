"""Values and helpers the tests share."""

from __future__ import annotations

import time
from typing import Any

from zerogen_comfy_nodes.account import Account

TEST_KEY = "zg_test_stubstubstub01"
LIVE_KEY = "zg_live_stubstubstub01"


def wait_for_sign_in(account: Account, sign_in_id: str, user: str = "default") -> dict[str, Any]:
    deadline = time.time() + 10
    while time.time() < deadline:
        status = account.sign_in_status(sign_in_id, user)
        if status["state"] != "pending":
            return status
        time.sleep(0.02)
    raise AssertionError("the sign-in never ended")
