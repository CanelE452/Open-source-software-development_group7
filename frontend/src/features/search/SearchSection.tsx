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

export const SearchSection: React.FC<SearchSectionProps> = ({
  defaultRepository = 'huggingface/transformers',
  onRepositoryChange,
  onSelectIssue,
}) => {
  const [activeRepository, setActiveRepository] = useState<string>(defaultRepository);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobStatus, setJobStatus] = useState<JobStatusResponse | null>(null);
  const [searchResponse, setSearchResponse] = useState<SearchIssuesResponse | null>(null);

  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);

  useEffect(() => {
    setActiveRepository(defaultRepository);
  }, [defaultRepository]);

  const syncRepository = (repo: string) => {
    setActiveRepository(repo);
    onRepositoryChange?.(repo);
  };

  // 저장소 분석 요청
  const handleAnalyzeRepo = async (repository: string) => {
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
      setIsSearching(false);
    }
  };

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

      <JobProgress jobStatus={jobStatus} />

      {searchError && (
        <div
          role="alert"
          style={{
            backgroundColor: '#fef2f2',
            border: '1px solid #fecaca',
            color: '#991b1b',
            padding: '12px 16px',
            borderRadius: '6px',
            marginBottom: '16px',
            fontSize: '14px',
          }}
        >
          ❌ <strong>검색 오류:</strong> {searchError}
        </div>
      )}

      {isSearching ? (
        <div
          style={{
            padding: '24px',
            textAlign: 'center',
            color: '#475569',
            backgroundColor: '#f8fafc',
            border: '1px solid #e2e8f0',
            borderRadius: '6px',
          }}
        >
          🔍 관련 Issue를 검색 중입니다...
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
