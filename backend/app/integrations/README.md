# Integrations

기본 담당: GitHub 연동은 신은지 (`@eunji8319`), Ollama 연동은 김민수 (`@mins-oo`).

GitHub와 Ollama 클라이언트를 둔다. API 요청과 응답 처리는 이곳에 두고 수집 로직은 `collection/`, 요약 로직은 `summarization/`에서 관리한다. GitHub 토큰은 서버 환경변수로 전달한다.

## GitHub

`github.py`의 `GitHubClient`가 GitHub REST API를 호출한다. `GITHUB_TOKEN`이 없어도 공개 저장소를 조회할 수 있으며, 토큰이 있으면 호출 제한이 완화된다. 저장소 없음·호출 제한·네트워크 오류는 `RepositoryNotFound`·`RateLimited`·`GitHubUnavailable`로 구분한다.

## Ollama

로컬 Ollama의 `/api/chat`에 요청한다. 기본 서버는 `http://127.0.0.1:11434`, 기본 모델은 `qwen3:4b-q4_K_M`이다. 루프백 주소만 허용하고 외부 리디렉션을 따라가지 않는다. 요약은 선택 기능이다.

### 사용 방법

```python
from backend.app.integrations.ollama import OllamaClient

ollama = OllamaClient()

try:
    response = ollama.chat("Hello World!")
    print(response)
finally:
    ollama.close()
```

`chat(prompt)`는 입력된 프롬프트에 대한 모델의 응답 텍스트를 반환한다.
