import { useEffect, useRef, useState } from 'react';
import { SearchForm } from './SearchForm';
import { JobProgress } from './JobProgress';
import { SearchResults } from './SearchResults';
import {
  EmbeddingState, SearchIssuesRequest, SearchIssuesResponse, JobStatusResponse, SearchIssueItem,
} from '../../types/api';
import { analyzeRepository, cancelAnalysis, getJobStatus, searchIssues } from '../../api/issueApi';

interface SearchSectionProps {
  onSelectIssue: (issue: SearchIssueItem, repository: string) => void;
}

function normalizeRepo(input: string) {
  const match = input.trim().match(/^(?:(?:https?:\/\/)?(?:www\.)?github\.com\/)?([\w-]+\/[\w.-]+)(?:\/.*)?$/i);
  return match?.[1].replace(/\.git$/, '') ?? '';
}

export function SearchSection({ onSelectIssue }: SearchSectionProps) {
  const [repository, setRepository] = useState('huggingface/transformers');
  const [method, setMethod] = useState<SearchIssuesRequest['method']>('semantic');
  const [job, setJob] = useState<JobStatusResponse | null>(null);
  const [response, setResponse] = useState<SearchIssuesResponse | null>(null);
  const [embedding, setEmbedding] = useState<EmbeddingState>('not_ready');
  const [analyzing, setAnalyzing] = useState(false);
  const [searching, setSearching] = useState(false);
  const [analysisError, setAnalysisError] = useState('');
  const [searchError, setSearchError] = useState('');
  const [lastSearch, setLastSearch] = useState<SearchIssuesRequest | null>(null);
  const [directIssue, setDirectIssue] = useState('');
  const generation = useRef(0);
  const pending = useRef<AbortController | null>(null);
  const snapshot = useRef<string | undefined>(undefined);

  useEffect(() => () => {
    generation.current++;
    pending.current?.abort();
  }, []);

  function resetSearch() {
    pending.current?.abort();
    setSearching(false);
    setSearchError('');
    setResponse(null);
    setLastSearch(null);
  }

  function resetRepository(value: string) {
    generation.current++;
    snapshot.current = undefined;
    setRepository(value);
    setJob(null);
    setAnalyzing(false);
    setAnalysisError('');
    setEmbedding('not_ready');
    setDirectIssue('');
    resetSearch();
  }

  async function analyze(limit?: number) {
    resetRepository(repository);
    const id = generation.current;
    setAnalyzing(true);
    try {
      const start = await analyzeRepository({ repository: repository.trim(), max_issues: limit });
      const deadline = Date.now() + 300000;
      while (id === generation.current && Date.now() < deadline) {
        const status = await getJobStatus(start.job_id);
        if (id !== generation.current) return;
        setJob({ ...status, job_id: start.job_id });
        if (status.state === 'failed') return;
        if (status.state === 'completed' || status.state === 'partial') {
          snapshot.current = status.collection?.snapshot_id;
          setEmbedding(status.progress.embedding_state ?? 'not_ready');
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
      if (id === generation.current) setAnalysisError('분석 상태 확인 시간이 지났습니다. 잠시 후 다시 확인하세요.');
    } catch (err) {
      if (id === generation.current) setAnalysisError(err instanceof Error ? err.message : '분석 요청에 실패했습니다.');
    } finally {
      if (id === generation.current) setAnalyzing(false);
    }
  }

  async function search(params: SearchIssuesRequest) {
    resetSearch();
    const controller = new AbortController();
    pending.current = controller;
    const semantic = params.method !== 'bm25';
    const request = { ...params, snapshot_id: snapshot.current };
    setLastSearch(request);
    setSearching(true);
    setMethod(params.method);
    try {
      const result = await searchIssues(request, controller.signal);
      if (controller.signal.aborted) return;
      snapshot.current = result.snapshot_id ?? undefined;
      setEmbedding(result.embedding_state ?? 'not_ready');
      setResponse(result);
    } catch (err) {
      if (controller.signal.aborted) return;
      setSearchError(err instanceof Error ? err.message : '검색에 실패했습니다.');
      if (semantic) setEmbedding('failed');
    } finally {
      if (!controller.signal.aborted) setSearching(false);
    }
  }

  const normalized = normalizeRepo(repository);
  const preparing = searching && method !== 'bm25' && embedding !== 'ready';
  return (
    <section>
      <SearchForm repository={repository} onRepositoryChange={resetRepository}
        method={method} onMethodChange={setMethod} onEdit={resetSearch}
        onAnalyzeRepo={analyze} onSearch={search} isAnalyzing={analyzing} isSearching={searching} />
      {analysisError && <p role="alert">{analysisError}</p>}
      <JobProgress jobStatus={job} embedding={preparing ? 'preparing' : embedding} />
      {analyzing && job?.job_id && ['queued', 'collecting'].includes(job.state) && (
        <button onClick={() => {
          const id = generation.current;
          cancelAnalysis(job.job_id!).catch(err => {
            if (generation.current === id) setAnalysisError(err.message);
          });
        }}>수집 취소</button>
      )}
      {searchError && lastSearch && (
        <div role="alert">
          <p>{searchError}</p>
          <div className="row">
            <button onClick={() => search(lastSearch)}>다시 시도</button>
            {lastSearch.method !== 'bm25' &&
              <button onClick={() => search({ ...lastSearch, method: 'bm25' })}>BM25로 검색</button>}
          </div>
        </div>
      )}
      {searching && <p role="status">{preparing
        ? '임베딩을 준비하고 있습니다. 첫 검색은 저장소 크기에 따라 몇 분 이상 걸릴 수 있습니다.'
        : '관련 이슈를 검색하고 있습니다.'}</p>}
      <SearchResults searchResponse={response}
        onSelectIssue={item => onSelectIssue(item, response?.repository || normalized)} />
      <details className="direct">
        <summary>이슈 번호로 바로 보기</summary>
        <form className="row" onSubmit={event => {
          event.preventDefault();
          if (!normalized) return;
          const number = Number(directIssue);
          onSelectIssue({
            number, title: 'Issue #' + number, state: null,
            html_url: 'https://github.com/' + normalized + '/issues/' + number, score: 0, score_type: '',
          }, normalized);
        }}>
          <label>이슈 번호
            <input type="number" required min={1} value={directIssue} onChange={e => setDirectIssue(e.target.value)} />
          </label>
          <button disabled={!normalized || !directIssue}>상세 보기</button>
        </form>
      </details>
    </section>
  );
}
