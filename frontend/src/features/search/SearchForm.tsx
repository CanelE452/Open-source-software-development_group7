import { useState } from 'react';
import { SearchIssuesRequest } from '../../types/api';

interface SearchFormProps {
  repository: string;
  method: SearchIssuesRequest['method'];
  onRepositoryChange: (value: string) => void;
  onMethodChange: (value: SearchIssuesRequest['method']) => void;
  onEdit: () => void;
  onAnalyzeRepo: (limit?: number) => void;
  onSearch: (params: SearchIssuesRequest) => void;
  isAnalyzing: boolean;
  isSearching: boolean;
}

export function SearchForm({
  repository, method, onRepositoryChange, onMethodChange, onEdit,
  onAnalyzeRepo, onSearch, isAnalyzing, isSearching,
}: SearchFormProps) {
  const [problem, setProblem] = useState('');
  const [error, setError] = useState('');
  const [environment, setEnvironment] = useState('');
  const [topK, setTopK] = useState('5');
  const [limit, setLimit] = useState('');

  return (
    <div className="search-input">
      <form className="row collect" onSubmit={event => {
        event.preventDefault();
        onAnalyzeRepo(limit ? Number(limit) : undefined);
      }}>
        <label className="grow">GitHub 저장소
          <input required placeholder="owner/repo 또는 GitHub URL" value={repository}
            onChange={e => onRepositoryChange(e.target.value)} />
        </label>
        <label>최대 이슈 수
          <input type="number" min={1} max={2000} placeholder="서버 기본값" value={limit}
            onChange={e => setLimit(e.target.value)} />
        </label>
        <button disabled={!repository.trim() || isAnalyzing}>
          {isAnalyzing ? '수집 중…' : '저장소 분석 시작'}
        </button>
      </form>
      <p className="hint">처음 사용하는 저장소는 먼저 분석하세요. 저장한 이슈는 다시 수집하지 않고 검색할 수 있습니다.</p>
      <form onChange={onEdit} onSubmit={event => {
        event.preventDefault();
        onSearch({
          repository: repository.trim(), problem: problem.trim(), method, top_k: Number(topK),
          error: error.trim() || undefined, environment: environment.trim() || undefined,
        });
      }}>
        <label>문제 설명
          <textarea required rows={3} placeholder="무엇을 하려 했고, 어떤 결과가 나왔나요?"
            value={problem} onChange={e => setProblem(e.target.value)} />
        </label>
        <details>
          <summary>오류 메시지와 환경 정보 추가 (선택)</summary>
          <div className="row">
            <label className="grow">오류 메시지
              <input value={error} onChange={e => setError(e.target.value)} />
            </label>
            <label className="grow">환경 정보
              <input value={environment} onChange={e => setEnvironment(e.target.value)} />
            </label>
          </div>
        </details>
        <div className="row">
          <label>검색 방식
            <select value={method} onChange={e => onMethodChange(e.target.value as SearchIssuesRequest['method'])}>
              <option value="semantic">의미 검색</option>
              <option value="bm25">단어 일치 (BM25)</option>
              <option value="hybrid">혼합 검색</option>
            </select>
          </label>
          <label>결과 개수
            <input type="number" required min={1} max={20} value={topK}
              onChange={e => setTopK(e.target.value)} />
          </label>
          <button className="primary" disabled={!repository.trim() || !problem.trim() || isAnalyzing || isSearching}>
            {isSearching ? '검색 중…' : '관련 이슈 검색'}
          </button>
        </div>
      </form>
    </div>
  );
}
