"""Backend for a local Unsloth server (Unsloth Desktop / `unsloth start`).

Unsloth serves an OpenAI-compatible chat-completions API on localhost
(default http://127.0.0.1:8888/v1) and speaks the same streaming and
tool-call wire format as any OpenAI-compatible router — see
https://docs.unsloth.ai/integrations/connect-python-sdk-to-unsloth — so
this is OpenAICompatProvider with Unsloth-specific defaults: no DNS
pinning (a local server has nothing to unblock) and a longer default
timeout, since a local model reprocesses the whole prompt from scratch
on every request (see the timeout comment in openai_compat.py).
"""

from talaria.providers.openai_compat import OpenAICompatProvider


class UnslothProvider(OpenAICompatProvider):
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "default",
        timeout_seconds: float = 600.0,
    ):
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            model=model,
            dns_pin=False,
            timeout_seconds=timeout_seconds,
        )
