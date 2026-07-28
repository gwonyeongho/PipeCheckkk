import { useEffect, useState } from 'react';
import Header from './components/Header';
import RealTimeMonitor from './components/RealTimeMonitor';
import InspectionReport from './components/InspectionReport';
import DetailModal from './components/DetailModal';
import { AppTab, InspectionItem, ReportMeta } from './types';
import { MOCK_INSPECTIONS, MOCK_REPORTS } from './data';
import { USE_MOCK } from './api/client';
import { getSessions } from './api/sessions';
import { getDefectsBySession, updateDefectReview } from './api/defects';
import { getReports } from './api/reports';
import { getOperators, getRobots } from './api/resources';
import { getSessionLogs } from './api/sessions';
import {
  apiDefectToInspectionItem,
  apiReportToReportMeta,
  apiSessionToReportMeta,
} from './api/adapters';
import type { ApiOperator, ApiRobot } from './types/api';

export default function App() {
  const [activeTab, setActiveTab] = useState<AppTab>('report'); // Default to Report tab to showcase the main report layout
  const [selectedItem, setSelectedItem] = useState<InspectionItem | null>(null);

  // Unread notifications count displayed in the header badge
  const [unreadNotifications, setUnreadNotifications] = useState<number>(3);

  // Lifted States
  const [reports, setReports] = useState<ReportMeta[]>(
    USE_MOCK ? MOCK_REPORTS : [],
  );
  const [inspections, setInspections] = useState<InspectionItem[]>(
    USE_MOCK ? MOCK_INSPECTIONS : [],
  );
  const [operators, setOperators] = useState<ApiOperator[]>([]);
  const [robots, setRobots] = useState<ApiRobot[]>([]);
  const [selectedDate, setSelectedDate] = useState<string>(
    USE_MOCK ? '2026-07-21' : '',
  );
  const [selectedReportId, setSelectedReportId] = useState<string>(
    USE_MOCK ? 'REP-20260721-001' : '',
  );
  const [newInspectionTrigger, setNewInspectionTrigger] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [backendConnected, setBackendConnected] = useState<boolean>(false);

  useEffect(() => {
    if (USE_MOCK) {
      setBackendConnected(false);
      setError(null);
      return;
    }

    const controller = new AbortController();
    const loadFastApiData = async () => {
      setLoading(true);
      setError(null);
      try {
        const [apiSessions, apiReports, apiOperators, apiRobots] =
          await Promise.all([
            getSessions(controller.signal),
            getReports(controller.signal),
            getOperators(controller.signal),
            getRobots(controller.signal),
          ]);

        const sessionData = await Promise.all(
          apiSessions.map(async (session) => {
            const [defects, logs] = await Promise.all([
              getDefectsBySession(session.id, controller.signal),
              getSessionLogs(session.id, controller.signal),
            ]);
            return { session, defects, logs };
          }),
        );

        const bySessionId = new Map(
          sessionData.map((entry) => [entry.session.id, entry]),
        );
        const reportIdBySessionId = new Map(
          apiReports.map((report) => [report.session_id, String(report.id)]),
        );
        const robotNameById = new Map(
          apiRobots.map((robot) => [robot.id, `${robot.name} (${robot.model})`]),
        );
        const operatorNameById = new Map(
          apiOperators.map((operator) => [
            operator.id,
            `${operator.name} (${operator.role})`,
          ]),
        );
        const nextReports = apiReports.length > 0
          ? apiReports.map((report) => {
              const entry = bySessionId.get(report.session_id);
              return apiReportToReportMeta(
                report,
                entry?.session,
                entry?.defects ?? [],
                entry?.logs ?? [],
                entry
                  ? robotNameById.get(entry.session.robot_id)
                  : undefined,
                entry?.session.approved_by == null
                  ? undefined
                  : operatorNameById.get(entry.session.approved_by),
              );
            })
          : sessionData.map((entry) =>
              apiSessionToReportMeta(
                entry.session,
                robotNameById.get(entry.session.robot_id),
                entry.session.approved_by == null
                  ? undefined
                  : operatorNameById.get(entry.session.approved_by),
              ),
            );
        const nextInspections = sessionData.flatMap((entry) =>
          entry.defects.map((defect) =>
            apiDefectToInspectionItem(
              defect,
              reportIdBySessionId.get(entry.session.id) ?? String(entry.session.id),
            ),
          ),
        );

        setReports(nextReports);
        setInspections(nextInspections);
        setOperators(apiOperators);
        setRobots(apiRobots);
        if (nextReports.length > 0) {
          setSelectedDate(nextReports[0].date);
          setSelectedReportId(nextReports[0].id);
        }
        setBackendConnected(true);
      } catch (caught) {
        if (controller.signal.aborted) return;
        setBackendConnected(false);
        setError(caught instanceof Error ? caught.message : 'FastAPI 연결에 실패했습니다.');
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };

    void loadFastApiData();
    return () => controller.abort();
  }, []);

  // Direct selection of the inspection item for detail modal
  const handleViewDefectDetail = (item: InspectionItem) => {
    setSelectedItem(item);
  };

  const handleUpdateInspection = (id: string, changes: Partial<InspectionItem>) => {
    const current = inspections.find((item) => item.id === id) ?? selectedItem;
    const nextStatus = changes.status ?? current?.status ?? '검토 필요';
    const nextActionType =
      changes.actionType ?? current?.actionType ?? '추가 정밀 관측';

    setInspections((prev) => {
      const exists = prev.some((item) => item.id === id);
      if (exists) return prev.map((item) => item.id === id ? { ...item, ...changes } : item);
      if (selectedItem?.id === id) return [{ ...selectedItem, ...changes }, ...prev];
      return prev;
    });
    setSelectedItem((prev) => prev?.id === id ? { ...prev, ...changes } : prev);

    if (!USE_MOCK && /^\d+$/.test(id)) {
      void updateDefectReview(Number(id), {
        review_status: nextStatus,
        action_type: nextActionType,
      }).catch((caught) => {
        setError(
          caught instanceof Error
            ? `결함 정보 저장 실패: ${caught.message}`
            : '결함 정보 저장에 실패했습니다.',
        );
      });
    }
  };

  const handleAddReport = (newReport: ReportMeta, newInsps: InspectionItem[]) => {
    setReports((prev) => [newReport, ...prev]);
    setInspections((prev) => [...newInsps, ...prev.filter((item) => item.reportId !== 'REP-LIVE-PENDING')]);
    setSelectedReportId(newReport.id);
    setSelectedDate(newReport.date);
    setActiveTab('report');
  };

  const handleStartNewInspection = () => {
    setNewInspectionTrigger((prev) => prev + 1);
    setActiveTab('realtime');
  };

  return (
    <div className="min-h-screen bg-[#f9f9ff] flex flex-col font-sans select-none antialiased">
      {/* Global Header */}
      <Header
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        unreadNotificationsCount={unreadNotifications}
      />

      {(loading || error || !USE_MOCK) && (
        <div
          role="status"
          className={`px-4 py-1.5 text-[11px] font-semibold border-b ${
            error
              ? 'bg-red-50 text-red-700 border-red-200'
              : backendConnected
              ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
              : 'bg-slate-50 text-slate-600 border-slate-200'
          }`}
        >
          {loading
            ? 'FastAPI 연결 확인 중...'
            : error
            ? `FastAPI 데이터 조회 실패: ${error}`
            : backendConnected
            ? 'FastAPI 연결됨'
            : 'Mock 모드'}
        </div>
      )}

      {/* Main Content Area based on selected Tab */}
      <div className="flex-1 flex flex-col">
        <div className={activeTab === 'realtime' ? 'flex-1 flex flex-col' : 'hidden'}>
          <RealTimeMonitor 
            onViewDefect={handleViewDefectDetail} 
            onNavigateToReport={() => setActiveTab('report')}
            newInspectionTrigger={newInspectionTrigger}
            onAddReport={handleAddReport}
            reportsCount={reports.length}
            inspectionsCount={inspections.length}
            inspections={inspections}
            onUpdateInspection={handleUpdateInspection}
            activeTab={activeTab}
            operators={operators}
            robots={robots}
          />
        </div>
        <div className={activeTab === 'report' ? 'flex-1 flex flex-col' : 'hidden'}>
          <InspectionReport 
            reports={reports}
            inspections={inspections}
            onUpdateInspection={handleUpdateInspection}
            selectedDate={selectedDate}
            setSelectedDate={setSelectedDate}
            selectedReportId={selectedReportId}
            setSelectedReportId={setSelectedReportId}
            onStartNewInspection={handleStartNewInspection}
          />
        </div>
      </div>

      {/* Pop-up AI Diagnostic Detail Modal */}
      {selectedItem && (
        <DetailModal
          key={selectedItem.id}
          item={selectedItem}
          onClose={() => setSelectedItem(null)}
          onActionSubmit={(id, action, status) => {
            // Decrease notification count when an action is taken
            setUnreadNotifications((prev) => Math.max(0, prev - 1));
            // Update the status and actionType of the item in inspections state!
            handleUpdateInspection(id, { status, actionType: action });
          }}
        />
      )}
    </div>
  );
}
