import { SearchIssuesResponse, SearchIssueItem, CollectionScope } from '../../types/api';

export function Scope({ scope }: { scope: CollectionScope | null }) {
  if (!scope) return <span>수집 범위 정보 없음</span>;
  const comments = scope.comment_status;
  return (
    <span>
      이슈 {scope.issue_count}건 · PR {scope.pull_requests_excluded}건 제외
      {comments && <> · 댓글 {scope.comment_count}/{scope.expected_comments}건
        {' '}({{ none: '미수집', partial: '일부 수집', complete: '완료' }[comments]})</>}
    </span>
  );
}

interface SearchResultsProps {
  searchResponse: SearchIssuesResponse | null;
  onSelectIssue: (issue: SearchIssueItem) => void;
}

const methods = { semantic: '의미 검색', bm25: '단어 일치', hybrid: '혼합 검색' };
const scores = { cosine: '코사인 유사도', passage_blend: '구간 종합 점수', rank_fusion: '순위 결합 점수', rerank: '재순위화 점수', bm25: 'BM25 점수', rrf: 'RRF 순위 점수' };

export function SearchResults({ searchResponse, onSelectIssue }: SearchResultsProps) {
  if (!searchResponse) return null;
  const { results, snapshot_id, collected_at, partial_collection, scope, method } = searchResponse;
  if (!snapshot_id) return <p role="status">저장한 이슈가 없습니다. 먼저 저장소 분석을 시작하세요.</p>;

  return (
    <section aria-label="검색 결과">
      <h2>{method && methods[method]} 결과 {results.length}건</h2>
      {partial_collection && <p className="warning">
        일부 수집된 자료에서 검색했습니다. {scope?.stop_reason} {scope?.comment_stop_reason}
      </p>}
      <div className="hint">
        <Scope scope={scope} />
        {collected_at && <> · {new Date(collected_at).toLocaleString()} 수집</>}
        {searchResponse.model && <div>검색 모델 {searchResponse.model.model_id}
          {searchResponse.model.secondary_model_id && <> + {searchResponse.model.secondary_model_id}</>}
        </div>}
        {searchResponse.model?.fallback === 'e5_unavailable' &&
          <p role="status">E5를 사용할 수 없어 MiniLM 구간 종합 점수로 검색했습니다.</p>}
        {method === 'hybrid' && <div>단어 일치와 MiniLM 구간 종합 검색(A3)을 결합했습니다.</div>}
        {searchResponse.model?.strategy && <div>
          {searchResponse.model.strategy}
          {searchResponse.model.translations === '1' && ' · 한영 번역으로 후보 확장'}
          {Number(searchResponse.model.rescored) > 0 &&
            <> · {searchResponse.model.scorer === 'qwen' ? 'Qwen3' : 'BGE'} 재순위화 {searchResponse.model.rescored}건</>}
        </div>}
        {searchResponse.model?.strategy === 'B2' && searchResponse.model.fallback &&
          <p role="status">새 검색 경로에 오류가 있어 B2로 검색했습니다. ({searchResponse.model.fallback})</p>}
        <div>스냅샷 <code>{snapshot_id}</code></div>
      </div>
      {results.length === 0 && <p role="status">{scope?.issue_count === 0
        ? '이 스냅샷에 수집된 이슈가 없습니다.'
        : '검색 조건과 일치하는 이슈가 없습니다. 다른 표현이나 검색 방식을 시도하세요.'}</p>}
      {results.map(item => {
        const ev = item.evidence;
        const kind = item.score_kind ?? (item.score_type === 'semantic' ? 'cosine' :
          item.score_type === 'hybrid' ? 'rrf' : 'bm25');
        return (
          <article key={item.number} data-number={item.number}>
            <div className="row">
              <strong>#{item.number}</strong>
              <span className={'state ' + item.state}>{item.state ?? '상태 미상'}</span>
              <span className="score">{scores[kind]} <b>{item.score.toFixed(4)}</b></span>
            </div>
            <h3>{item.title}</h3>
            {!ev && <p className="hint">표시할 원문 근거가 없습니다.</p>}
            {ev && ev.excerpt.trim() === item.title.trim() && <p className="hint">근거는 위 제목입니다.</p>}
            {ev && ev.excerpt.trim() !== item.title.trim() && (
              <figure>
                <figcaption>{ev.source_type === 'title' ? '제목' :
                  ev.source_type === 'comment' ? '댓글 #' + ev.comment_id : '본문'} 원문</figcaption>
                <blockquote>{ev.excerpt}</blockquote>
                {(ev.before || ev.after) && (
                  <details className="context">
                    <summary>앞뒤 원문 보기</summary>
                    <div>{ev.before}<mark>{ev.excerpt}</mark>{ev.after}</div>
                  </details>
                )}
              </figure>
            )}
            <div className="row">
              <button onClick={() => onSelectIssue(item)}>상세 보기</button>
              {(ev?.url || item.html_url) && (
                <a href={ev?.url || item.html_url} target="_blank" rel="noreferrer">GitHub 원문 ↗</a>
              )}
            </div>
          </article>
        );
      })}
    </section>
  );
}
