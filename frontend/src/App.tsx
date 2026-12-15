// frontend/src/App.tsx
import { useState } from 'react';
import { SearchSection } from './features/search/SearchSection';
import { IssueDetailSection } from './features/issue-detail/IssueDetailSection';
import { SearchIssueItem } from './types/api';

import { USE_MOCK } from './api/issueApi';

export default function App() {
  const [selectedIssue, setSelectedIssue] = useState<SearchIssueItem | null>(null);
  const [currentRepository, setCurrentRepository] = useState<string>('huggingface/transformers');

  return (
    <main>
      <header className="masthead">
        <h1>Issue Finder</h1>
        {USE_MOCK && <strong role="status">예시 데이터</strong>}
        <p>문제 상황을 한국어로 설명하면 관련 GitHub 이슈와 근거를 찾습니다.</p>
      </header>
      <div hidden={!!selectedIssue}>
        <SearchSection
          onSelectIssue={(issue, repository) => {
            setCurrentRepository(repository);
            setSelectedIssue(issue);
          }}
        />
      </div>
      {selectedIssue && (
        <IssueDetailSection
          selectedIssue={selectedIssue}
          repository={currentRepository}
          onBack={() => setSelectedIssue(null)}
        />
      )}
    </main>
  );
}
