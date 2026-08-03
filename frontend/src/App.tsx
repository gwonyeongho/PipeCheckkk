import { useEffect, useState } from 'react';
import Header from './components/Header';
import RealTimeMonitor from './components/RealTimeMonitor';
import InspectionReport from './components/InspectionReport';
import PriorityMap from './components/PriorityMap';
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
  uiStatusToDefectUpdate,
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

  useEffect(() => {
    if (USE_MOCK) {
      console.info('[FastAPI] Mock 모드로 실행 중입니다.');
      return;
    }

    const controller = new AbortController();
    const loadFastApiData = async () => {
      console.info('[FastAPI] 연결 확인 중...');
      try {
        const [sessionsResult, reportsResult, operatorsResult, robotsResult] =
          await Promise.allSettled([
            getSessions(controller.signal),
            getReports(controller.signal),
            getOperators(controller.signal),
            getRobots(controller.signal),
          ]);

        if (sessionsResult.status === 'rejected') {
          throw sessionsResult.reason;
        }

        const apiSessions = sessionsResult.value;
        const apiReports =
          reportsResult.status === 'fulfilled' ? reportsResult.value : [];
        const apiOperators =
          operatorsResult.status === 'fulfilled' ? operatorsResult.value : [];
        const apiRobots =
          robotsResult.status === 'fulfilled' ? robotsResult.value : [];

        if (reportsResult.status === 'rejected') {
          console.warn('[FastAPI] 보고서 조회 실패: 세션 기반 목록을 표시합니다.', reportsResult.reason);
        }
        if (operatorsResult.status === 'rejected') {
          console.warn('[FastAPI] 운영자 조회 실패: 운영자 ID로 표시합니다.', operatorsResult.reason);
        }
        if (robotsResult.status === 'rejected') {
          console.warn('[FastAPI] 로봇 조회 실패: 로봇 ID로 표시합니다.', robotsResult.reason);
        }

        const sessionData = await Promise.all(
          apiSessions.map(async (session) => {
            const [defectsResult, logsResult] = await Promise.allSettled([
              getDefectsBySession(session.id, controller.signal),
              getSessionLogs(session.id, controller.signal),
            ]);
            if (defectsResult.status === 'rejected') {
              console.warn(`[FastAPI] 세션 ${session.id} 결함 조회 실패`, defectsResult.reason);
            }
            if (logsResult.status === 'rejected') {
              console.warn(`[FastAPI] 세션 ${session.id} 로그 조회 실패`, logsResult.reason);
            }
            return {
              session,
              defects: defectsResult.status === 'fulfilled' ? defectsResult.value : [],
              logs: logsResult.status === 'fulfilled' ? logsResult.value : [],
            };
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
        console.info('[FastAPI] 연결됨');
      } catch (caught) {
        if (controller.signal.aborted) return;
        const message =
          caught instanceof Error ? caught.message : 'FastAPI 연결에 실패했습니다.';
        console.error('[FastAPI] 데이터 조회 실패:', message);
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
      const statusUpdate = uiStatusToDefectUpdate(nextStatus);
      void updateDefectReview(Number(id), {
        ...statusUpdate,
        action_type: nextActionType,
      }).catch((caught) => {
        console.error(
          '[FastAPI] 결함 정보 저장 실패:',
          caught instanceof Error ? caught.message : '알 수 없는 오류',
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
        <div className={activeTab === 'priority' ? 'flex-1 flex flex-col' : 'hidden'}>
          <PriorityMap active={activeTab === 'priority'} />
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
