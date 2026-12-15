import httpx
from backend.app.core.config import get_settings

class OllamaClient:
    def __init__(self) -> None:
        settings = get_settings()
        url = httpx.URL(settings.ollama_base_url)
        if (url.scheme not in ("http", "https") or url.host not in {"127.0.0.1", "::1", "localhost"}
                or url.userinfo or url.query or url.fragment or url.path != "/"):
            raise ValueError("로컬 Ollama 주소만 사용할 수 있습니다.")
        self.model = settings.ollama_model
        if not self.model or self.model.lower().endswith(("-cloud", ":cloud")):
            raise ValueError("로컬 요약 모델이 필요합니다.")
        self.client = httpx.Client(
            base_url=settings.ollama_base_url,
            timeout=httpx.Timeout(300.0, connect=4.0),
            trust_env=False,
            follow_redirects=False,
        )

    def chat(self, prompt: str) -> str:
        response = self.client.post(
            "/api/chat",
            json={
                "model": self.model,
                "messages": [
                    {"role": "user", "content": prompt}
                ],
                "format": "json",
                "think": False,
                "stream": False,
                "options": {
                    "num_ctx": 8192,
                    "num_predict": 1800,
                    "temperature": 0.1,
                },
            },
        )

        response.raise_for_status()
        data = response.json()

        content = data["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Ollama 응답에 요약이 없습니다.")
        return content

    def close(self) -> None:
        self.client.close()
