import { useState } from 'react';
import Header from './components/Header';
import RealTimeMonitor from './components/RealTimeMonitor';
import InspectionReport from './components/InspectionReport';
import DetailModal from './components/DetailModal';
import { AppTab, InspectionItem, ReportMeta } from './types';
import { MOCK_INSPECTIONS, MOCK_REPORTS } from './data';

export default function App() {
  const [activeTab, setActiveTab] = useState<AppTab>('realtime');
  const [selectedItem, setSelectedItem] = useState<InspectionItem | null>(null);

  // Unread notifications count displayed in the header badge
  const [unreadNotificationsCount, setUnreadNotificationsCount] = useState<number>(0);

  // Lifted States
  const [reports, setReports] = useState<ReportMeta[]>(MOCK_REPORTS);
  const [inspections, setInspections] = useState<InspectionItem[]>(MOCK_INSPECTIONS);
  const [selectedDate, setSelectedDate] = useState<string>('2026-07-21');
  const [selectedReportId, setSelectedReportId] = useState<string>('REP-20260721-001');
  const [newInspectionTrigger, setNewInspectionTrigger] = useState<number>(0);

  // Direct selection of the inspection item for detail modal
  const handleViewDefectDetail = (item: InspectionItem) => {
    setSelectedItem(item);
  };

  const handleSelectItem = (item: InspectionItem) => {
    setSelectedItem(item);
  };

  const handleUpdateInspection = (id: string, changes: Partial<InspectionItem>) => {
    setInspections((prev) => {
      const exists = prev.some((item) => item.id === id);
      if (exists) return prev.map((item) => item.id === id ? { ...item, ...changes } : item);
      if (selectedItem?.id === id) return [{ ...selectedItem, ...changes }, ...prev];
      return prev;
    });
    setSelectedItem((prev) => prev?.id === id ? { ...prev, ...changes } : prev);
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
        unreadNotificationsCount={unreadNotificationsCount}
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
          />
        </div>
        <div className={activeTab === 'report' ? 'flex-1 flex flex-col' : 'hidden'}>
          <InspectionReport
            onSelectItem={handleSelectItem}
            reports={reports}
            setReports={setReports}
            inspections={inspections}
            setInspections={setInspections}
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
            setUnreadNotificationsCount((prev) => Math.max(0, prev - 1));
            // Update the status and actionType of the item in inspections state!
            handleUpdateInspection(id, { status, actionType: action });
          }}
        />
      )}
    </div>
  );
}
