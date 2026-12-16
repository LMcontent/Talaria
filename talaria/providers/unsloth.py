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
    def discover(self):
        """Probe the configured endpoint only; no chat data or generation."""
        page = self.client.with_options(timeout=6, max_retries=0).models.list()
        result = {}
        for model in page.data[:256]:
            mid = model.id
            if isinstance(mid, str) and 0 < len(mid.strip()) <= 512:
                loaded = getattr(model, 'loaded', None)
                result[mid] = loaded if isinstance(loaded, bool) else None
        return result

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "default",
        timeout_seconds: float = 600.0,
    ):
        from urllib.parse import urlsplit

        base_url = base_url.strip().rstrip('/')
        parts = urlsplit(base_url)
        if (parts.scheme not in ('http', 'https') or not parts.hostname
                or parts.username is not None or parts.query or parts.fragment):
            raise ValueError('Invalid UNSLOTH_BASE_URL')
        if not model.strip():
            raise ValueError('Set UNSLOTH_MODEL to the ID from /v1/models')
        super().__init__(
            api_key=api_key,
            direct=True,
            base_url=base_url if parts.path else base_url + '/v1',
            model=model.strip(),
            dns_pin=False,
            timeout_seconds=timeout_seconds,
        )
