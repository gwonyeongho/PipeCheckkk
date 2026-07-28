import type {
  DefectSeverity,
  InspectionItem,
  InspectionLog,
  ReportMeta,
} from '../types';
import type {
  ApiDefect,
  ApiDriveLog,
  ApiReport,
  ApiSession,
} from '../types/api';
import { getDefectSnapshotUrl } from './defects';
import { resolveMediaUrl } from './media';

export type UiSessionStatus =
  | '점검 전'
  | '점검 중'
  | '점검 중지'
  | '복귀 중'
  | '복귀 완료';

export function getApiId(value: { id: number }): number {
  return value.id;
}

export function normalizeSeverity(severity: string): DefectSeverity {
  switch (severity.toLowerCase()) {
    case 'critical':
      return 'critical';
    case 'warning':
      return 'warning';
    case 'normal':
    default:
      return 'normal';
  }
}

export function normalizeSessionStatus(status: string): UiSessionStatus {
  switch (status.toLowerCase()) {
    case 'running':
      return '점검 중';
    case 'paused':
      return '점검 중지';
    case 'returning':
      return '복귀 중';
    case 'completed':
      return '복귀 완료';
    default:
      return '점검 전';
  }
}

export function getDefectTypeLabel(
  defectType: string,
): '균열' | '표면손상' | '막힘' {
  switch (defectType.trim().toUpperCase()) {
    case 'CRACK':
    case '균열':
      return '균열';
    case 'BLOCKAGE':
    case '막힘':
      return '막힘';
    case 'SURFACE_DAMAGE':
    case '표면손상':
      return '표면손상';
    default:
      console.warn(`알 수 없는 결함 유형 "${defectType}"을 표면손상으로 표시합니다.`);
      return '표면손상';
  }
}

function formatSeoulDateTime(value: string | null): { date: string; time: string } {
  const parsed = value ? new Date(value) : new Date(Number.NaN);
  if (Number.isNaN(parsed.getTime())) return { date: '', time: '' };

  return {
    date: parsed.toLocaleDateString('sv-SE', { timeZone: 'Asia/Seoul' }),
    time: parsed.toLocaleTimeString('ko-KR', {
      timeZone: 'Asia/Seoul',
      hour12: false,
    }),
  };
}

export function apiDefectToInspectionItem(
  defect: ApiDefect,
  reportId = String(defect.session_id),
): InspectionItem {
  const displayedAt = formatSeoulDateTime(defect.detected_at);
  const snapshotUrl = defect.snapshot_path.trim()
    ? resolveMediaUrl(defect.snapshot_path)
    : getDefectSnapshotUrl(defect.id);

  return {
    id: String(defect.id),
    reportId,
    defectType: getDefectTypeLabel(defect.defect_type),
    severity: normalizeSeverity(defect.severity),
    date: displayedAt.date,
    time: displayedAt.time,
    location: `출발점 기준 ${defect.approx_position_m}m`,
    imageUrl: snapshotUrl,
    confidence: defect.confidence,
    recommendation: '추가 검토 필요',
    aiModel: 'Unknown',
    status: defect.review_status ?? '검토 필요',
    actionType: defect.action_type ?? '추가 정밀 관측',
    timeline: [],
  };
}

function formatDuration(start: string | null, end: string | null): string {
  if (!start || !end) return '00:00:00';
  const milliseconds = new Date(end).getTime() - new Date(start).getTime();
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return '00:00:00';
  const totalSeconds = Math.floor(milliseconds / 1000);
  return [
    Math.floor(totalSeconds / 3600),
    Math.floor((totalSeconds % 3600) / 60),
    totalSeconds % 60,
  ].map((part) => String(part).padStart(2, '0')).join(':');
}

export function apiSessionToReportMeta(
  session: ApiSession,
  robotName?: string,
  operatorName?: string,
): ReportMeta {
  const total = Number(session.defect_summary?.total ?? 0);
  const critical = Number(session.defect_summary?.critical ?? 0);
  const healthScore = Math.max(0, Math.min(100, 100 - critical * 8 - (total - critical) * 2));

  return {
    id: String(session.id),
    region: `점검 구역 ${session.district_id}`,
    robotName: robotName ?? `로봇 ${session.robot_id}`,
    operatorName: operatorName ?? (
      session.approved_by === null ? '정보 없음' : `운영자 ${session.approved_by}`
    ),
    date: formatSeoulDateTime(session.started_at).date,
    duration: formatDuration(session.started_at, session.ended_at),
    totalInspected: total,
    criticalCount: critical,
    healthScore,
    gradeZone: healthScore >= 90 ? 'A 구역' : healthScore >= 80 ? 'B 구역' : 'C 구역',
  };
}

export function apiReportToReportMeta(
  report: ApiReport,
  session: ApiSession | undefined,
  defects: ApiDefect[],
  logs: ApiDriveLog[],
  robotName?: string,
  operatorName?: string,
): ReportMeta {
  const criticalCount = defects.filter(
    (defect) => normalizeSeverity(defect.severity) === 'critical',
  ).length;
  const healthScore = Math.max(
    0,
    Math.min(100, 100 - criticalCount * 8 - (defects.length - criticalCount) * 2),
  );
  const generatedAt = formatSeoulDateTime(report.generated_at);

  return {
    id: String(report.id),
    region: session ? `점검 구역 ${session.district_id}` : `세션 ${report.session_id}`,
    robotName: robotName ?? (
      session ? `로봇 ${session.robot_id}` : '정보 없음'
    ),
    operatorName: operatorName ?? (
      session?.approved_by == null ? '정보 없음' : `운영자 ${session.approved_by}`
    ),
    date: generatedAt.date,
    duration: session
      ? formatDuration(session.started_at, session.ended_at)
      : '00:00:00',
    totalInspected: defects.length,
    criticalCount,
    healthScore,
    gradeZone: healthScore >= 90 ? 'A 구역' : healthScore >= 80 ? 'B 구역' : 'C 구역',
    inspectionLogs: logs.map(apiDriveLogToUiLog).reverse(),
  };
}

export function apiDriveLogToUiLog(log: ApiDriveLog): InspectionLog {
  const displayedAt = formatSeoulDateTime(log.logged_at);
  return {
    time: displayedAt.time,
    text: log.note ?? log.command ?? log.agent_state ?? '주행 상태 기록',
    type: 'info',
  };
}

// TODO: 결함별 전·포착·후 타임라인 저장 구조가 확정되면 timeline 변환을 연결한다.
