import { AudienceProfileScreen } from "../screens/AudienceProfileScreen";
import { AudiencesOverviewScreen } from "../screens/AudiencesOverviewScreen";
import { IntegrationsScreen } from "../screens/IntegrationsScreen";
import { ResultsScreen } from "../screens/ResultsScreen";
import type { ReactNode } from "react";
import type { LeadWorkflowView, Screen } from "../types/navigation";

export function renderScreen(
  screen: Screen,
  resultsNavigation: {
    leadProductId?: string;
    newLeadsSince?: string;
    onShowAllLeads?: () => void;
    listRequestId?: number;
    view: LeadWorkflowView;
    onViewChange: (view: LeadWorkflowView) => void;
    accountControl?: ReactNode;
    toolbarHost?: HTMLDivElement | null;
    runId?: string;
    runHeader?: ReactNode;
    runEmpty?: { title: string; body: string };
  } = {
    listRequestId: 0,
    view: "this_week",
    onViewChange: () => undefined,
  },
  audienceNavigation: {
    defaultFolderId?: string;
    overviewProductId?: string;
    savedRunId?: string;
    savedChatId?: string;
    searchViewKey?: number;
    onSearchChatChange?: () => void;
    onOpenLeads?: () => void;
    onOpenAudience: (id: string, productId: string) => void;
    onOpenRun?: (runId: string, productId: string) => void;
    onRunStarted?: (runId: string) => void;
  } = {
    onOpenAudience: () => undefined,
  },
) {
  switch (screen) {
    case "audiences":
      return <AudiencesOverviewScreen productId={audienceNavigation.overviewProductId} onOpenAudience={audienceNavigation.onOpenAudience} onOpenRun={audienceNavigation.onOpenRun} />;
    case "integrations":
      return <IntegrationsScreen />;
    case "results":
      return (
        <ResultsScreen
          leadProductId={resultsNavigation.leadProductId}
          newLeadsSince={resultsNavigation.newLeadsSince}
          onShowAllLeads={resultsNavigation.onShowAllLeads}
          listRequestId={resultsNavigation.listRequestId}
          workflowView={resultsNavigation.view}
          onWorkflowViewChange={resultsNavigation.onViewChange}
          accountControl={resultsNavigation.accountControl}
          toolbarHost={resultsNavigation.toolbarHost}
          runId={resultsNavigation.runId}
          runHeader={resultsNavigation.runHeader}
          runEmpty={resultsNavigation.runEmpty}
        />
      );
    default:
      return <AudienceProfileScreen defaultFolderId={audienceNavigation.defaultFolderId}
        onOpenLeads={audienceNavigation.onOpenLeads} onRunStarted={audienceNavigation.onRunStarted}
        savedChatId={audienceNavigation.savedChatId} searchViewKey={audienceNavigation.searchViewKey}
        onSearchChatChange={audienceNavigation.onSearchChatChange} />;
  }
}
