// frontend/src/features/issue-detail/IssueDetailSection.tsx
import React, { useState, useEffect, useRef } from 'react';
import { SummaryDashboard } from './SummaryDashboard';
import { IssueBodyAndComments } from './IssueBodyAndComments';
import { SearchIssueItem, IssueDetailResponse, IssueSummaryResponse } from '../../types/api';
import { getIssueDetail, getIssueSummary } from '../../api/issueApi';

interface IssueDetailSectionProps {
  selectedIssue: SearchIssueItem | null;
  repository: string;
  onBack: () => void;
}

export const IssueDetailSection: React.FC<IssueDetailSectionProps> = ({
  selectedIssue,
  repository,
  onBack,
}) => {
  const [detail, setDetail] = useState<IssueDetailResponse | null>(null);
  const [summary, setSummary] = useState<IssueSummaryResponse | null>(null);
  const [isDetailLoading, setIsDetailLoading] = useState(false);
  const [isSummaryLoading, setIsSummaryLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);

  const summaryRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!selectedIssue || !repository) return;

    const controller = new AbortController();
    setDetail(null);
    setSummary(null);
    setDetailError(null);
    setSummaryError(null);

    const [owner, repo] = repository.split('/');
    if (!owner || !repo) {
      setDetailError(`유효하지 않은 저장소 경로입니다: "${repository}" (owner/repo 형식 필요)`);
      return;
    }

    // 1. Issue 상세 조회
    const fetchDetail = async () => {
      try {
        setIsDetailLoading(true);
        const res = await getIssueDetail(owner, repo, selectedIssue.number, AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]));
        if (!controller.signal.aborted) {
          setDetail(res);
        }
      } catch (err: unknown) {
        if (!controller.signal.aborted) {
          setDetailError(
            err instanceof Error ? err.message : 'Issue 상세 내용을 불러오는 중 오류가 발생했습니다.'
          );
        }
      } finally {
        if (!controller.signal.aborted) {
          setIsDetailLoading(false);
        }
      }
    };

    const timer = window.setTimeout(fetchDetail, 0);
    return () => {
      clearTimeout(timer);
      controller.abort();
      summaryRequest.current?.abort();
    };
  }, [selectedIssue, repository]);

  const fetchSummary = async () => {
    if (!selectedIssue) return;
    const [owner, repo] = repository.split('/');
    const controller = new AbortController();
    summaryRequest.current = controller;
    setSummaryError(null);
    setSummary(null);
    setIsSummaryLoading(true);
    try {
      const result = await getIssueSummary(owner, repo, selectedIssue.number, AbortSignal.any([
        controller.signal, AbortSignal.timeout(310000),
      ]));
      if (!controller.signal.aborted) setSummary(result);
    } catch (err) {
      if (!controller.signal.aborted) {
        setSummaryError(err instanceof Error ? err.message : '요약 요청에 실패했습니다.');
      }
    } finally {
      if (!controller.signal.aborted) setIsSummaryLoading(false);
    }
  };

  if (!selectedIssue) return null;

  return (
    <section style={{ marginTop: '24px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px' }}>
        <button
          onClick={onBack}
          style={{ padding: '6px 12px', cursor: 'pointer', backgroundColor: '#f1f5f9', border: '1px solid #cbd5e1', borderRadius: '4px' }}
        >
          ← 검색 결과 목록으로 돌아가기
        </button>
        <span style={{ fontSize: '13px', color: '#64748b' }}>
          저장소: <code>{repository}</code> · <strong>#{selectedIssue.number}</strong>
        </span>
      </div>

      <div className="row">
        <a href={selectedIssue.html_url} target="_blank" rel="noreferrer">GitHub 이슈 원문 ↗</a>
        <button onClick={fetchSummary} disabled={isSummaryLoading || !detail}>
          {summary || summaryError ? '요약 다시 요청' : '로컬 Ollama로 요약'}
        </button>
      </div>
      <p className="hint">상세 본문과 댓글은 GitHub에서 새로 조회합니다. 검색 당시의 수집 범위와 다를 수 있습니다.</p>
      {summaryError && (
        <div
          role="alert"
          style={{
            padding: '12px 16px',
            marginBottom: '16px',
            backgroundColor: '#fffbeb',
            border: '1px solid #fde68a',
            borderRadius: '8px',
            color: '#92400e',
            fontSize: '14px',
          }}
        >
          ⚠️ <strong>AI 요약 조회 불가:</strong> {summaryError}
          <div style={{ fontSize: '12px', marginTop: '4px', color: '#b45309' }}>
            아래 원문 본문과 댓글은 계속 확인할 수 있습니다.
          </div>
        </div>
      )}

      {/* AI 요약 대시보드 */}
      <SummaryDashboard summary={summary} isLoading={isSummaryLoading} />

      {/* 원문 상세 조회 오류 안내 */}
      {detailError ? (
        <div
          role="alert"
          style={{
            padding: '16px',
            backgroundColor: '#fef2f2',
            border: '1px solid #fecaca',
            borderRadius: '8px',
            color: '#991b1b',
            fontSize: '14px',
          }}
        >
          ❌ <strong>Issue 상세 조회 오류:</strong> {detailError}
        </div>
      ) : (
        /* 원문 본문 및 댓글 */
        <IssueBodyAndComments detail={detail} isLoading={isDetailLoading} />
      )}
    </section>
  );
};
