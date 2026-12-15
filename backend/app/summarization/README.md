# Summarization

기본 담당: 김민수 (`@mins-oo`).

Issue 본문과 댓글을 분석하고 요약하는 코드를 추가한다. 프롬프트, 요약 항목, 원문 근거 연결을 담당한다. Ollama 통신은 `integrations/`에 둔다.

## 처리 과정

1. GitHub Issue URL 입력
2. URL에서 owner, repo, issue number 추출
3. GitHub API를 통해 Issue 본문과 댓글 수집
4. Pydantic 모델에서 JSON Schema 생성
5. Issue 데이터와 JSON Schema를 프롬프트에 포함
6. Ollama LLM을 이용한 요약 생성
7. JSON 파싱 및 Pydantic 스키마 검증

## 요약 항목

| 필드 | 설명 |
|---|---|
| problem | Issue에서 보고한 문제와 증상 |
| conditions | 문제 발생 환경 및 조건 |
| solution | 제안되거나 확인된 해결 방법 |
| discussion | 댓글에서 논의한 내용과 결론 |
| follow_up | 후속 작업 및 추가 확인 사항 |
| unknowns | 원문만으로 확인할 수 없는 정보 |

각 항목은 `text`와 `evidence`로 구성된다.

`evidence`에는 다음 정보가 포함된다.

- `url`: 근거가 되는 Issue 또는 댓글 URL
- `excerpt`: 원문에서 발췌한 문장
- `source_type`: `issue_body` 또는 `comment`
- `comment_id`: 댓글 근거의 댓글 ID

## 요약 상태

- `completed`: 요약 생성 완료
- `insufficient_evidence`: 요약에 필요한 정보나 근거 부족
- `failed`: 요약 처리 실패

## 실행

저장소 루트에서 [백엔드와 화면](../../../README.md)을 실행한다. 로컬 Ollama에 `qwen3:4b-q4_K_M` 또는 `OLLAMA_MODEL`로 지정한 로컬 모델을 준비한다. 상세 화면에서 **로컬 Ollama로 요약**을 누르면 `POST /api/repositories/{owner}/{repo}/issues/{number}/summary`가 최신 원문을 조회한다. 연결에 실패해도 이슈 원문과 검색은 사용할 수 있다.

`summarize.py`에서 프롬프트와 출력 검증을, `integrations/ollama.py`에서 통신을 담당한다. 근거는 해당 이슈·댓글의 URL과 식별자를 확인하고 발췌가 실제 원문에 들어 있는지 검사한다. 별도 검증 도구는 [테스트 안내](../../tests/README.md)에 있다.
