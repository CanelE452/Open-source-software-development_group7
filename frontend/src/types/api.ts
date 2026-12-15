export interface HealthResponse {
  status: 'ok';
  service: 'issue-finder';
}

// 1. 공통 에러 응답 타입
export interface ApiDomainError {
  error: {
    code:
      | 'invalid_repository'
      | 'not_found'
      | 'rate_limited'
      | 'upstream_unavailable'
      | 'search_unavailable'
      | 'summary_unavailable'
      | string;
    message: string;
    detail?: unknown;
  };
}

// 공통 수집 범위 객체 (docs/api-contract.md 기준)
export interface CollectionScope {
  state: string;
  per_page: number;
  max_issues: number;
  pages_fetched: number;
  issue_count: number;
  pull_requests_excluded: number;
  requests_made?: number;
  raw_count?: number;
  duplicates?: number;
  stop_reason?: string | null;
  comment_requests?: number;
  comment_count?: number;
  expected_comments?: number;
  comment_status?: 'none' | 'partial' | 'complete' | null;
  comment_stop_reason?: string | null;
}

// 2. 수집 시작 (POST /api/repositories/analyze)
export interface AnalyzeRepoRequest {
  repository: string;
  max_issues?: number;
}

export interface AnalyzeRepoResponse {
  job_id: string;
  repository: string;
  state: 'queued' | 'collecting' | 'indexing' | 'completed' | 'partial' | 'failed';
}

// 3. 분석 진행 상태 (GET /api/repositories/jobs/{job_id})
export type EmbeddingState = 'not_ready' | 'preparing' | 'ready' | 'failed';

export interface JobStatusResponse {
  job_id?: string;
  repository?: string;
  state: 'queued' | 'collecting' | 'indexing' | 'completed' | 'partial' | 'failed';
  progress: {
    collected_issues: number;
    collected_comments: number;
    indexed: boolean;
    issue_requests?: number;
    comment_requests?: number;
    pages_fetched?: number;
    raw_count?: number;
    pull_requests_excluded?: number;
    embedding_state?: EmbeddingState;
  };
  collection: {
    repository?: string;
    snapshot_id: string;
    collected_at: string;
    scope: CollectionScope;
    partial_collection: boolean;
    notes: string[]; // [수정] string -> string[]
  } | null;
  error: {
    code: string;
    message: string;
  } | null;
  created_at?: string;
  updated_at?: string;
}

// 4. 이슈 검색 (POST /api/search)
export interface SearchIssuesRequest {
  repository: string;
  problem: string;
  snapshot_id?: string;
  error?: string;
  environment?: string;
  method: 'bm25' | 'semantic' | 'hybrid';
  top_k: number; // 1~20
}

export interface SearchIssueItem {
  number: number;
  title: string;
  html_url: string;
  score: number;
  score_type: string;
  state: string | null;
  score_kind?: 'cosine' | 'passage_blend' | 'rank_fusion' | 'rerank' | 'bm25' | 'rrf' | null;
  evidence?: {
    source_type: 'title' | 'issue_body' | 'comment';
    comment_id: number | null;
    url: string;
    excerpt: string;
    before?: string;
    after?: string;
    start: number;
    end: number;
  } | null;
}

export interface SearchIssuesResponse {
  repository?: string;
  method?: 'bm25' | 'semantic' | 'hybrid';
  model?: { model_id: string; model_revision: string; secondary_model_id?: string; secondary_model_revision?: string; fusion?: string; fallback?: string; strategy?: string; scorer?: string; translations?: string; rescored?: string } | null;
  results: SearchIssueItem[];
  snapshot_id: string | null;
  collected_at: string | null;
  partial_collection: boolean;
  scope: CollectionScope | null;
  embedding_state?: EmbeddingState;
}

// 5. 이슈 상세 (GET /api/repositories/{owner}/{repo}/issues/{number})
export interface IssueComment {
  id: number | null;
  html_url: string | null;
  body: string | null;
  author: string | null;
  created_at: string | null;
}

export interface IssueDetailResponse {
  repository?: string;
  number: number;
  title: string;
  html_url: string;
  state: string;
  body: string | null;
  author: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  comments: IssueComment[];
  comment_count: number;
  collected_at?: string;
  partial_collection: boolean;
  notes: string[]; // [수정] string -> string[]
}

// 6. 이슈 요약 (POST /api/repositories/{owner}/{repo}/issues/{number}/summary)
export interface EvidenceItem {
  url: string;
  excerpt: string;
  source_type: 'issue_body' | 'comment'; // [수정] string 제거
  comment_id?: number | null;
}

export interface SummaryField {
  text: string | null; // [수정] string -> string | null
  evidence: EvidenceItem[];
}

export interface IssueSummaryResponse {
  repository?: string;
  number?: number;
  html_url?: string;
  problem: SummaryField;
  conditions: SummaryField;
  solution: SummaryField;
  discussion: SummaryField;
  follow_up: SummaryField;
  unknowns: SummaryField;
  status: 'completed' | 'insufficient_evidence' | 'failed';
  partial_collection: boolean;
}
