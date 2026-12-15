import { EmbeddingState, JobStatusResponse } from '../../types/api';
import { Scope } from './SearchResults';

const states = {
  queued: '분석 대기', collecting: '수집 중', indexing: 'SQLite에 저장 중',
  completed: '전체 수집 완료', partial: '일부 수집 완료', failed: '분석 실패',
};
const labels = {
  not_ready: '첫 검색 시 준비', preparing: '준비 중', ready: '준비 완료', failed: '검색 실패',
};

export function JobProgress({ jobStatus, embedding }: {
  jobStatus: JobStatusResponse | null;
  embedding: EmbeddingState;
}) {
  if (!jobStatus) return null;
  const { state, progress, collection, error } = jobStatus;
  return (
    <div className="progress" role="status">
      <strong>{states[state]}</strong>
      {progress.indexed && <> · SQLite 저장 완료 · 임베딩 {labels[embedding]}</>}
      {collection && progress.indexed && (
        <>
          <div><Scope scope={collection.scope} /></div>
          <div className="hint">스냅샷 <code>{collection.snapshot_id}</code></div>
          {collection.partial_collection && <span className="warning">{collection.notes.join(' ')}</span>}
        </>
      )}
      {error && <p role="alert">{error.message}</p>}
    </div>
  );
}
