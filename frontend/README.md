# 프런트엔드

담당은 김서현(`@narnia0302-cloud`)입니다. 기본 모드에서 실제 API를 호출합니다. `VITE_USE_MOCK=true`를 명시하면 화면에 **예시 데이터**가 표시됩니다.

## 설치와 개발

저장소 루트에서 Node.js 24 LTS를 사용합니다. 백엔드는 별도 터미널에서 `127.0.0.1:8000`으로 실행합니다.

Windows PowerShell:

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev
```

Ubuntu:

```bash
npm --prefix frontend ci
npm --prefix frontend run dev
```

개발 화면: `http://127.0.0.1:5173`. Vite가 `/api` 요청을 백엔드로 전달합니다. 프런트엔드에 GitHub 토큰 등 비밀 정보를 넣지 않습니다. 특히 `VITE_` 환경 변수는 브라우저에 공개됩니다.

## 확인 명령

Windows PowerShell에서 저장소 루트 기준:

```powershell
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

Ubuntu에서 저장소 루트 기준:

```bash
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

빌드 결과는 `frontend/dist/`에 생성됩니다. 루트에서 `npm --prefix frontend run preview`를 실행하면 이 정적 빌드를 확인할 수 있습니다. API 통합 확인에는 `/api` 프록시가 있는 개발 서버를 사용합니다.

## 폴더 경계

```text
src/
  api/                   서버 호출
  types/                 API 입력·출력 타입
  components/            재사용 UI
  features/
    search/              입력, 검색 상태, 결과 목록
    issue-detail/        Issue·댓글, 요약, 근거 링크
  App.tsx                앱 진입 화면
  main.tsx               React 시작점
```

작업 전 루트의 `CONTRIBUTING.md`, `docs/architecture.md`, `docs/api-contract.md`를 확인합니다. API 변경은 백엔드 담당자와 조율하고 타입·문서를 함께 수정합니다.

## 실제 API 연동 확인

1. [실행 방법](../README.md)을 따라 검색 패키지도 설치합니다. `VITE_USE_MOCK`을 비우거나 `false`로 설정하고 백엔드와 Vite를 각각 시작합니다.
2. 공개 저장소를 입력하고 필요하면 최대 이슈 수(1~2,000)를 조정해 **저장소 분석 시작**을 누릅니다. 이슈와 댓글 범위, 저장 여부, 일부 수집 사유를 확인합니다.
3. **문제 설명**에 한국어 증상을 입력합니다. 기본 의미 검색과 단어 일치·혼합 검색의 방식, 순위, 원문 및 링크를 비교합니다. 스냅샷이 없거나 범위만 없는 경우, BM25 결과 0건, 부분 수집 안내를 구분합니다.
4. **상세 보기**에서 본문과 최신 댓글을 확인합니다. **로컬 Ollama로 요약**은 선택 사항입니다. 요약이 실패하더라도 원문을 열고 결과 목록으로 돌아갈 수 있습니다.
5. 저장소 전환·재검색 시 이전 응답이 섞이지 않아야 합니다. 임베딩 모델 실패 시 다시 시도하거나 직접 BM25로 전환합니다. 네트워크·서버 오류나 빈 결과에서 예시 카드가 나타나면 안 됩니다.
