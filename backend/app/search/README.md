# Search

기본 담당: 김민재 (`@CanelE452`).

SQLite 스냅샷에서 BM25·Semantic·Hybrid 검색을 수행한다. 실행 방법은 [저장·검색 안내](../../../docs/sqlite-search.md)를 참고한다.

## Python 인터페이스

```python
from backend.app.search import SearchEngine
from backend.app.storage import SQLiteRepository

with SQLiteRepository("data/database/issues.sqlite3") as repository:
    engine = SearchEngine(repository)
    result = engine.search(
        "owner/repository", "database locked",
        error="WinError 32", environment="Windows", method="bm25", top_k=5,
    )
    print(result.to_dict())
```

`problem`은 필수이며 `method`는 `bm25 | semantic | hybrid`, `top_k`는 정수 1~20이다. `snapshot_id`를 생략하면 수집 시각이 가장 최근인 스냅샷을 사용한다. 다른 저장소의 스냅샷을 지정하면 오류다.

응답에는 `repository`, `method`, `results`, `snapshot`, `model`이 들어간다. 결과는 Issue 번호·제목·URL·점수·점수 종류를, 스냅샷은 ID·내용 해시·수집 시각·범위·부분 수집 여부를 담는다. 스냅샷이 없으면 `snapshot: null`과 빈 결과를 반환한다.

## 검색 방식

- BM25: 제목·본문·댓글 전체를 Unicode 단어와 `casefold`로 검색한다. `k1=1.5`, `b=0.75`이며 한국어 형태소 분석은 하지 않는다. 일치 단어가 없으면 빈 결과를 반환한다.
- Semantic: 문서 임베딩의 코사인 유사도로 정렬한다. 관련성 임계값을 두지 않아 낮거나 음수인 점수도 포함될 수 있다.
- Hybrid: 전체 BM25·Semantic 순위를 RRF `sum(1 / (60 + rank))`로 결합한다.

동점이면 Issue 번호 오름차순으로 정렬한다. `score_type`은 각각 `bm25`, `cosine`, `rrf`이며 점수는 해결 확률이 아니다.

## 모델과 캐시

Semantic·Hybrid는 `backend/requirements-search.txt` 설치 후 `SentenceTransformerEmbedder`를 엔진에 전달한다.

```python
from backend.app.search import SentenceTransformerEmbedder

with SQLiteRepository("data/database/issues.sqlite3") as repository:
    engine = SearchEngine(repository, SentenceTransformerEmbedder())
    result = engine.search("owner/repository", "database locked", method="hybrid")
```

기본 모델은 [paraphrase-multilingual-MiniLM-L12-v2](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2), revision은 `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`다. CPU에서 384차원 정규화 벡터를 생성하며 `trust_remote_code=False`로 로드한다. 다른 모델은 ID와 40자리 commit SHA를 함께 지정한다.

첫 임베딩 요청에 모델을 내려받는다. 이후 `local_files_only=True`로 로컬 모델만 사용할 수 있다. 설치·모델 로드 실패는 오류로 반환한다. 서버의 `ISSUE_FINDER_EMBEDDING_MODEL`은 `minilm`(기본) 또는 `e5`를 지원한다. E5는 [intfloat/multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) 리비전 `614241f622f53c4eeff9890bdc4f31cfecc418b3`을 사용한다.

- 제목·본문·댓글을 구분하고 Markdown 문단과 코드 블록 경계를 보존한다. 각 구간에 제목 앞 24토큰까지 붙이고 정규화한 입력을 실제 토크나이저로 확인한다. 특수 토큰 포함 MiniLM은 128, E5는 512토큰이다. E5에만 `query: `와 `passage: `를 붙인다. 긴 구간은 최대 16토큰을 겹쳐 나눈다.
- 질의는 증상을 우선하고 남는 길이에 맞는 오류·환경 정보를 함께 쓴다. 전체 구간을 비교한 뒤 이슈별 최고 코사인 유사도를 사용한다. 질의 자체가 여러 창이면 창별 최고점의 평균으로 정렬한다. 발췌는 같은 이슈에서 양식 제목이나 기대 동작 등을 제외하고 남은 구간 중 유사도가 가장 높은 원문을 사용한다. 표시할 구간이 없어도 이슈의 점수와 순위는 유지한다. 혼합 순위는 이슈 단위로 합친다.
- `passage-v2-title24-overlap16`, 입력 역할, 토큰 한도와 정규화된 입력의 해시를 모델명·리비전과 함께 SQLite 키로 쓴다. 이전 문서 캐시와 분리한다. 원문 위치는 현재 스냅샷에서 구성하고, 마지막으로 준비한 색인은 저장소·시점·내용 해시와 모델 설정이 일치할 때 재사용한다. 질의는 매번 계산한다.

벡터 개수·차원·유한값·0벡터를 검사한다. 모델 가중치 변경 시 revision을, 전처리나 임베딩 정책 변경 시 전처리 버전을 갱신한다.

## 테스트

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_search.py backend/tests/test_embeddings.py -q
```

단위 테스트는 고정 벡터로 검색·RRF·캐시를 확인한다. 실제 모델 비교와 평가 범위는 [평가 안내](../../../evaluation/README.md)에 정리한다.
