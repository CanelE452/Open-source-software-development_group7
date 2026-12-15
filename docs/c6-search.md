# 한국어 증상 검색 실행

C6는 선택 기능이다. API 서버를 실행할 때 ISSUE_FINDER_C6_MODELS에 모델 폴더의 절대 경로를 지정하면 활성화된다. 설정을 비우고 다시 실행하면 기존 옵션으로 돌아간다. SQLite 스냅샷과 모델 파일은 각자 준비하며 저장소에 포함하지 않는다.

## 모델 준비

Python 3.12 및 NVIDIA GPU에서 확인했다. 별도 가상환경에 기본 의존성과 CUDA 지원 PyTorch 2.9.1을 준비한 뒤 python -m pip install -r backend/requirements-c6.txt 로 검색 의존성을 설치한다. 검증 환경은 CUDA 12.8, RTX 4070이다. 모델 로드는 로컬 전용이다. 아래 리비전의 전체 추론 파일을 미리 준비한다.

- embeddings 아래에 sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 (e8f8c211226b894fcb81acc59f3b34ba3efd5f42) 및 intfloat/multilingual-e5-small (614241f622f53c4eeff9890bdc4f31cfecc418b3)의 Hugging Face 캐시를 배치한다. models--조직--이름/snapshots/리비전/ 구조를 유지한다.
- opus 폴더에는 Helsinki-NLP/opus-mt-ko-en (e42d1f41b66194e6d10512f8a27bebc1f4f5097e)의 모델 가중치와 설정, 어휘, SentencePiece 파일을 둔다.
- bge 폴더에는 BAAI/bge-reranker-v2-m3 (953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e)의 가중치와 설정, 토크나이저를 둔다.

## 실행 예시

프로젝트 루트에서 실제 경로로 바꿔 실행한다. 검색에 사용할 이슈가 들어 있는 DB가 필요하다.

~~~powershell
$env:ISSUE_FINDER_C6_MODELS = (Resolve-Path './data/models/c6').Path
$env:ISSUE_FINDER_DB_PATH = (Resolve-Path './data/database/issues.sqlite3').Path
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
~~~

의미 검색에서 결과 5개를 요청한다. 응답의 model.strategy가 C6인지 확인한다. B2로 복귀한 경우 model.fallback과 모델 파일, GPU 환경을 확인한다. 각 후보의 재순위화 점수는 확률이 아니다. 근거 원문은 같은 이슈의 수집된 구간에서 제공한다.

## 평가 범위

고정한 한국어 40문항과 16개 목표 이슈에서 기존 순위 결합 B2는 상위 5개 적중 21건, C6는 32건이었다. 같은 평가 자료로 방식을 선정했으며 다른 데이터에서의 성능은 별도 검증이 필요하다.
