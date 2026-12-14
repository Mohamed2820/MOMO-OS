"""An opt-in probe of the configured provider. Never runs without a key.

Every other test in this repository runs without a secret: the model is faked
and the network is never touched. This file is the one exception, and it is
skipped with a printed reason unless the operator asks for it and supplies the
key through the environment at run time. Nothing here reads a key from the
repository, a workflow secret or a file that ships with the product.
"""
from __future__ import annotations

import json
import os
import unittest
import urllib.error
import urllib.request

from intelligence.autonomy import providers

OPT_IN_ENV = "MOMO_LIVE_PROVIDER_TEST"


def _reason() -> str | None:
    profile = providers.active_profile()
    if os.environ.get(OPT_IN_ENV) != "1":
        return f"set {OPT_IN_ENV}=1 and {profile.api_key_env} to probe the live provider"
    if not os.environ.get(profile.api_key_env, "").strip():
        return f"{profile.api_key_env} is not set"
    return None


class LiveProviderTests(unittest.TestCase):
    def test_the_configured_provider_answers(self) -> None:
        reason = _reason()
        if reason is not None:
            print(f"SKIPPED (opt-in live test): {reason}", flush=True)
            self.skipTest(reason)
        profile = providers.active_profile()
        settings = providers.load_model_settings()
        payload = json.dumps({
            "model": settings.model,
            "messages": [{"role": "user", "content": "Reply with exactly: ready"}],
            "max_tokens": 64,
        }).encode("utf-8")
        request = urllib.request.Request(
            settings.api_url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {os.environ[profile.api_key_env]}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as error:
            self.fail(f"the live provider did not answer: {error}")
        self.assertTrue(body.get("choices"), body)
        self.assertTrue(body.get("model"), body)


if __name__ == "__main__":
    unittest.main()
