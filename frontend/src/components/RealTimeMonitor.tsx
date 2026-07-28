import { useState, useEffect, useRef } from 'react';
import { Play, Pause, RotateCcw, AlertTriangle, ShieldCheck, Activity, Wifi, Radio, Sliders, Eye, RefreshCw, Info, Ban, HelpCircle, CheckCircle2, Plus, X, Clock, Calendar, Power } from 'lucide-react';
import { SEWER_IMAGES } from '../data';
import { AppTab, InspectionItem, InspectionLog, ReportMeta, STATUS_OPTIONS } from '../types';
import { USE_MOCK } from '../api/client';
import { createSession, getSessionLogs, updateSession } from '../api/sessions';
import { createCaptureDefect, getDefectsBySession } from '../api/defects';
import { apiDefectToInspectionItem, apiDriveLogToUiLog, getApiId } from '../api/adapters';
import type { ApiOperator, ApiRobot } from '../types/api';
import { createReport } from '../api/reports';

interface RealTimeMonitorProps {
  onViewDefect: (item: InspectionItem) => void;
  onNavigateToReport: () => void;
  newInspectionTrigger: number;
  onAddReport: (newReport: ReportMeta, newInsps: InspectionItem[]) => void;
  reportsCount: number;
  inspectionsCount: number;
  inspections: InspectionItem[];
  activeTab?: AppTab;
  onUpdateInspection: (id: string, changes: Partial<InspectionItem>) => void;
  operators: ApiOperator[];
  robots: ApiRobot[];
}

// Extensive list of 9 mock defect items to support real center-table pagination (1, 2, 3)
const PAGINATED_DEFECTS: InspectionItem[] = [
  // Page 1
  {
    id: 'INSP-001',
    defectType: '이음부 결합',
    severity: 'critical',
    date: '2026-07-20',
    time: '13:38:34',
    location: 'MH-22905 ~ MH-22439',
    imageUrl: SEWER_IMAGES.image5,
    reportId: 'REP-20260720-001',
    confidence: 94.8,
    aiModel: 'SewerNet-V4.2',
    status: '검토 필요',
    coordinates: '37.4624, 126.8268',
    camId: 'SW-D04-012',
    originalImageId: '#IMG_24905',
    recommendation: '이음부 간격이 허용 범위를 초과하여 누수 및 토사 유입의 위험이 높습니다. 3개월 이내 부분 비굴착 보수 공사(CIPP 패커 공법)를 권장합니다.',
    timeline: []
  },
  {
    id: 'INSP-002',
    defectType: '퇴적물',
    severity: 'warning',
    date: '2026-07-20',
    time: '13:32:11',
    location: 'MH-22439 ~ MH-22102',
    imageUrl: SEWER_IMAGES.image7,
    reportId: 'REP-20260720-001',
    confidence: 91.2,
    aiModel: 'SewerNet-V4.2',
    status: '미처리',
    coordinates: '37.4619, 126.8255',
    camId: 'SW-D04-010',
    originalImageId: '#IMG_24810',
    recommendation: '퇴적물이 관로 저부의 30% 이상을 차지하고 있어 통수 능력을 저하시킵니다. 고압 준설차 청소가 권고됩니다.',
    timeline: []
  },
  {
    id: 'INSP-003',
    defectType: '균열',
    severity: 'warning',
    date: '2026-07-20',
    time: '13:24:08',
    location: 'MH-22102 ~ MH-21840',
    imageUrl: SEWER_IMAGES.image8,
    reportId: 'REP-20260720-001',
    confidence: 93.5,
    aiModel: 'SewerNet-V4.2',
    status: '담당자 배정',
    coordinates: '37.4611, 126.8241',
    camId: 'SW-D04-008',
    originalImageId: '#IMG_24750',
    recommendation: '종방향 표면 미세 균열이 발생했습니다. 즉각 붕괴 위험은 없으나 주기적 모니터링이 필요합니다.',
    timeline: []
  },
  // Page 2
  {
    id: 'INSP-004',
    defectType: '표면 균열',
    severity: 'warning',
    date: '2026-07-20',
    time: '14:15:10',
    location: 'MH-22439 ~ MH-22102',
    imageUrl: SEWER_IMAGES.image4,
    reportId: 'REP-20260720-001',
    confidence: 89.2,
    aiModel: 'SewerNet-V4.2',
    status: '담당자 배정',
    coordinates: '37.4615, 126.8248',
    camId: 'SW-D04-011',
    originalImageId: '#IMG_24888',
    recommendation: '구조적 균열이 미세하게 감지되었습니다. 주기적인 균열 상태 관찰을 추천합니다.',
    timeline: []
  },
  {
    id: 'INSP-005',
    defectType: '수목 뿌리 침투',
    severity: 'critical',
    date: '2026-07-20',
    time: '15:10:18',
    location: 'MH-21510 ~ MH-21200',
    imageUrl: SEWER_IMAGES.image9,
    reportId: 'REP-20260720-001',
    confidence: 98.4,
    aiModel: 'SewerNet-V4.2',
    status: '미처리',
    coordinates: '37.4590, 126.8210',
    camId: 'SW-D04-015',
    originalImageId: '#IMG_25100',
    recommendation: '관로 내부로 가로수 뿌리가 자라 침입했습니다. 커터를 투입해 뿌리를 제거한 뒤 부분 보수가 시급합니다.',
    timeline: []
  },
  {
    id: 'INSP-006',
    defectType: '관 파손',
    severity: 'critical',
    date: '2026-07-20',
    time: '15:45:22',
    location: 'MH-21200 ~ MH-20900',
    imageUrl: SEWER_IMAGES.image5,
    reportId: 'REP-20260720-001',
    confidence: 95.1,
    aiModel: 'SewerNet-V4.2',
    status: '검토 필요',
    coordinates: '37.4582, 126.8202',
    camId: 'SW-D04-017',
    originalImageId: '#IMG_25205',
    recommendation: '관 외벽 일부 파손으로 인해 주변 토사가 유입될 위험이 감지되었습니다. 부분 비굴착 수밀 보강 공사가 제안됩니다.',
    timeline: []
  },
  // Page 3
  {
    id: 'INSP-007',
    defectType: '토사 퇴적',
    severity: 'warning',
    date: '2026-07-20',
    time: '16:02:11',
    location: 'MH-20900 ~ MH-20600',
    imageUrl: SEWER_IMAGES.image7,
    reportId: 'REP-20260720-001',
    confidence: 92.0,
    aiModel: 'SewerNet-V4.2',
    status: '미처리',
    coordinates: '37.4571, 126.8191',
    camId: 'SW-D04-019',
    originalImageId: '#IMG_25301',
    recommendation: '관로 바닥에 흙과 사토가 가라앉아 흐름을 지연시키고 있습니다. 기계식 준설 청소를 지시해 주십시오.',
    timeline: []
  },
  {
    id: 'INSP-008',
    defectType: '유수 유출',
    severity: 'warning',
    date: '2026-07-20',
    time: '16:22:45',
    location: 'MH-20600 ~ MH-20300',
    imageUrl: SEWER_IMAGES.image8,
    reportId: 'REP-20260720-001',
    confidence: 90.7,
    aiModel: 'SewerNet-V4.2',
    status: '담당자 배정',
    coordinates: '37.4560, 126.8180',
    camId: 'SW-D04-022',
    originalImageId: '#IMG_25410',
    recommendation: '관로 이음부 틈새로 맑은 지하수가 내부로 유입되는 양상입니다. 이음 수밀 수리를 시행해 주십시오.',
    timeline: []
  },
  {
    id: 'INSP-009',
    defectType: '이음부 이탈',
    severity: 'critical',
    date: '2026-07-20',
    time: '16:50:34',
    location: 'MH-20300 ~ MH-20000',
    imageUrl: SEWER_IMAGES.image5,
    reportId: 'REP-20260720-001',
    confidence: 96.2,
    aiModel: 'SewerNet-V4.2',
    status: '검토 필요',
    coordinates: '37.4549, 126.8169',
    camId: 'SW-D04-025',
    originalImageId: '#IMG_25502',
    recommendation: '접합 지점의 관이 축 방향으로 심하게 미끄러져 벌어졌습니다. 누수 방지를 위한 패커 공법 긴급 보수가 추천됩니다.',
    timeline: []
  }
];

export default function RealTimeMonitor({ 
  onViewDefect, 
  onNavigateToReport,
  newInspectionTrigger,
  onAddReport,
  reportsCount,
  inspectionsCount,
  inspections,
  activeTab,
  onUpdateInspection,
  operators,
  robots,
}: RealTimeMonitorProps) {
  
  // Robot Status State: '점검 중' | '점검 중지' | '복귀 중' | '복귀 완료' | '점검 전'
  const [status, setStatus] = useState<'점검 중' | '점검 중지' | '복귀 중' | '복귀 완료' | '점검 전'>('점검 전');

  // Frozen distance snapshot when manual defect adding is clicked
  const [manualDefectDistance, setManualDefectDistance] = useState<number>(0);

  // Center Defect Table Page (1, 2, 3)
  const [defectPage, setDefectPage] = useState<number>(1);
  
  // State to control visibility of the final inspection result popup
  const [showResultPopup, setShowResultPopup] = useState<boolean>(false);

  // Parameter states for Inspection Setup
  const [inspectionSection, setInspectionSection] = useState<string>('광주광역시 하남산단 6번로');
  const [pipeType, setPipeType] = useState<string>('PVC (400 mm)');
  const [inspectionDirection, setInspectionDirection] = useState<string>('정방향');
  const [startLocation, setStartLocation] = useState<string>('MH-22905');
  const [inspectionStartTime, setInspectionStartTime] = useState<string>('2026-07-20 13:30:15');
  const [selectedRobotId, setSelectedRobotId] = useState<number | null>(null);
  const [selectedOperatorId, setSelectedOperatorId] = useState<number | null>(null);

  // Popup visibility states
  const [showSetupPopup, setShowSetupPopup] = useState<boolean>(false);
  const [showManualAddPopup, setShowManualAddPopup] = useState<boolean>(false);

  // Manual Defect Form States
  const [manualDefectType, setManualDefectType] = useState<string>('균열');
  const [manualSeverity, setManualSeverity] = useState<string>('warning');
  const [manualCaptureUrl, setManualCaptureUrl] = useState<string>('');
  const [isCapturing, setIsCapturing] = useState<boolean>(false);
  const [isStartingSession, setIsStartingSession] = useState<boolean>(false);
  const [activeSessionId, setActiveSessionId] = useState<number | null>(null);
  const [completedSessionId, setCompletedSessionId] = useState<number | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);

  // Dynamic Defects list state
  const [defects, setDefects] = useState<InspectionItem[]>(() => USE_MOCK ? [
    {
      id: 'INSP-001',
      defectType: '이음부 결합',
      severity: 'critical',
      date: '2026-07-20',
      time: '13:38:34',
      location: 'MH-22905 ~ MH-22439',
      imageUrl: SEWER_IMAGES.image5,
      reportId: 'REP-20260720-001',
      confidence: 94.8,
      aiModel: 'SewerNet-V4.2',
      status: '검토 필요',
      coordinates: '37.4624, 126.8268',
      camId: 'SW-D04-012',
      originalImageId: '#IMG_24905',
      recommendation: '이음부 간격이 허용 범위를 초과하여 누수 및 토사 유입의 위험이 높습니다. 3개월 이내 부분 비굴착 보수 공사(CIPP 패커 공법)를 권장합니다.',
      timeline: []
    },
    {
      id: 'INSP-002',
      defectType: '퇴적물',
      severity: 'warning',
      date: '2026-07-20',
      time: '13:32:11',
      location: 'MH-22439 ~ MH-22102',
      imageUrl: SEWER_IMAGES.image7,
      reportId: 'REP-20260720-001',
      confidence: 91.2,
      aiModel: 'SewerNet-V4.2',
      status: '미처리',
      coordinates: '37.4619, 126.8255',
      camId: 'SW-D04-010',
      originalImageId: '#IMG_24810',
      recommendation: '퇴적물이 관로 저부의 30% 이상을 차지하고 있어 통수 능력을 저하시킵니다. 고압 준설차 청소가 권고됩니다.',
      timeline: []
    },
    {
      id: 'INSP-003',
      defectType: '균열',
      severity: 'warning',
      date: '2026-07-20',
      time: '13:24:08',
      location: 'MH-22102 ~ MH-21840',
      imageUrl: SEWER_IMAGES.image8,
      reportId: 'REP-20260720-001',
      confidence: 93.5,
      aiModel: 'SewerNet-V4.2',
      status: '담당자 배정',
      coordinates: '37.4611, 126.8241',
      camId: 'SW-D04-008',
      originalImageId: '#IMG_24750',
      recommendation: '종방향 표면 미세 균열이 발생했습니다. 즉각 붕괴 위험은 없으나 주기적 모니터링이 필요합니다.',
      timeline: []
    }
  ] : []);

  useEffect(() => {
    if (selectedRobotId === null && robots.length > 0) {
      setSelectedRobotId(robots[0].id);
    }
    if (selectedOperatorId === null && operators.length > 0) {
      setSelectedOperatorId(operators[0].id);
    }
  }, [operators, robots, selectedOperatorId, selectedRobotId]);

  // Synchronize changes made in DetailModal popup back to defects
  useEffect(() => {
    setDefects((prevDefects) => {
      return prevDefects.map((def) => {
        const found = inspections.find((ins) => ins.id === def.id);
        if (found) {
          return { ...def, status: found.status, actionType: found.actionType };
        }
        return def;
      });
    });
  }, [inspections]);

  // Simulation states
  const [distance, setDistance] = useState<number>(0.00);
  const [speed, setSpeed] = useState<number>(0.00); // m/s
  const [battery, setBattery] = useState<number>(USE_MOCK ? 100 : 0); // %
  const [latency, setLatency] = useState<number>(USE_MOCK ? 31 : 0); // ms
  const [timeStr, setTimeStr] = useState<string>('14:55:04');
  const [dateStr, setDateStr] = useState<string>(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  });

  // Dynamic Live Driving Logs
  const [logs, setLogs] = useState<InspectionLog[]>(USE_MOCK ? [
    { time: '13:30:15', text: '정밀 하수관 탐사 개시 준비 완료. 관로 진입 대기 중.', type: 'success' },
    { time: '13:30:00', text: '시스템 자체 점검 완료 - 통신 상태 양호.', type: 'info' },
  ] : []);
  const [completedInspectionLogs, setCompletedInspectionLogs] = useState<InspectionLog[]>([]);

  // Helper to add logs in real-time
  const addLog = (text: string, type: 'info' | 'warn' | 'success' | 'alert' = 'info') => {
    const now = new Date();
    const curTime = now.toTimeString().split(' ')[0];
    setLogs((prev) => [
      { time: curTime, text, type },
      ...prev,
    ]);
  };

  // References for interval
  const intervalRef = useRef<any>(null);

  useEffect(() => {
    if (USE_MOCK || activeTab !== 'realtime') return;

    const controller = new AbortController();
    let disposed = false;

    const refreshFastApiData = async () => {
      try {
        if (!activeSessionId) return;
        const [serverLogs, serverDefects] = await Promise.all([
          getSessionLogs(activeSessionId, controller.signal),
          getDefectsBySession(activeSessionId, controller.signal),
        ]);
        if (disposed) return;

        if (serverLogs.length > 0) {
          setLogs(serverLogs.map(apiDriveLogToUiLog).reverse());
        }

        if (serverDefects.length > 0) {
          const adapted = serverDefects.map((defect) =>
            apiDefectToInspectionItem(defect),
          );
          setDefects((previous) => {
            const localPending = previous.filter((item) => item.reportId === 'REP-LIVE-PENDING');
            const serverIds = new Set(adapted.map((item) => item.id));
            return [...localPending.filter((item) => !serverIds.has(item.id)), ...adapted];
          });
        }
      } catch (error) {
        if (controller.signal.aborted || disposed) return;
        console.warn('FastAPI 실시간 조회 실패:', error);
      }
    };

    void refreshFastApiData();
    const polling = window.setInterval(() => void refreshFastApiData(), 3000);
    return () => {
      disposed = true;
      controller.abort();
      window.clearInterval(polling);
    };
  }, [activeSessionId, activeTab]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    if (status === '점검 중' && USE_MOCK) {
      video.play().catch(() => addLog('브라우저의 자동 재생 제한으로 영상 재생에 실패했습니다.', 'warn'));
    } else if (status === '점검 전') {
      video.pause();
      video.currentTime = 0;
    } else {
      video.pause();
    }
  }, [status]);

  const captureCurrentFrame = async () => {
    const video = videoRef.current;
    if (!video || video.readyState < 2) throw new Error('캡처할 영상 화면이 아직 준비되지 않았습니다.');

    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const context = canvas.getContext('2d');
    if (!context) throw new Error('화면 캡처 기능을 사용할 수 없습니다.');
    context.drawImage(video, 0, 0, canvas.width, canvas.height);

    const capturedAt = new Date().toISOString();
    const response = await fetch('/api/captures', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: canvas.toDataURL('image/png'), capturedAt })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '캡처 저장에 실패했습니다.');
    return result.url as string;
  };

  const handleOpenManualDefect = async () => {
    if (status !== '점검 중' && status !== '점검 중지') return;
    setManualDefectDistance(distance);
    setIsCapturing(true);
    try {
      const captureUrl = await captureCurrentFrame();
      setManualCaptureUrl(captureUrl);
      setShowManualAddPopup(true);
    } catch (error) {
      alert(error instanceof Error ? error.message : '화면 캡처에 실패했습니다.');
    } finally {
      setIsCapturing(false);
    }
  };

  // Synchronize time display
  useEffect(() => {
    const tInterval = setInterval(() => {
      const now = new Date();
      setTimeStr(now.toTimeString().split(' ')[0]);
      setDateStr(`${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`);
    }, 1000);
    return () => clearInterval(tInterval);
  }, []);

  // Distance tracking
  useEffect(() => {
    if (status === '점검 중') {
      intervalRef.current = setInterval(() => {
        setDistance((prev) => {
          let nextDist = +(prev + 0.05).toFixed(2);
          if (nextDist > 120.00) {
            nextDist = 10.00; // loop
          }
          return nextDist;
        });

        // Randomly flutter speed, battery, latency slightly
        setSpeed((s) => {
          const change = (Math.random() * 0.04 - 0.02);
          const next = +(s + change).toFixed(2);
          return next > 0.3 ? 0.15 : next < 0.05 ? 0.12 : next;
        });
        setBattery((b) => (Math.random() > 0.85 ? Math.max(10, b - 1) : b));
        setLatency((l) => {
          const change = Math.floor(Math.random() * 6 - 3);
          return Math.max(20, Math.min(100, l + change));
        });
      }, 800);
    } else if (status === '복귀 중') {
      // In return state, decrease distance to 0
      intervalRef.current = setInterval(() => {
        setDistance((prev) => {
          let nextDist = +(prev - 0.80).toFixed(2);
          if (nextDist <= 0) {
            nextDist = 0;
            setStatus('복귀 완료');
            addLog('로봇 출발지 원점 안전 복귀 완료 - 복귀 완료 상태 대기', 'success');
            setSpeed(0);
            if (intervalRef.current) clearInterval(intervalRef.current);
          }
          return nextDist;
        });
        setSpeed(0.80); // fast return speed
        setLatency((l) => Math.max(20, l + Math.floor(Math.random() * 4 - 2)));
      }, 400);
    } else {
      if (intervalRef.current) clearInterval(intervalRef.current);
    }

    return () => {
      if (intervalRef.current) clearInterval(intervalRef.current);
    };
  }, [status]);

  // Pause driving when navigating away to other tabs like 'report'
  useEffect(() => {
    if (activeTab && activeTab !== 'realtime' && status === '점검 중') {
      setStatus('점검 중지');
      addLog('사용자가 대시보드/보고서 화면으로 이동하여 로봇 주행이 일시중지되었습니다.', 'warn');
      setSpeed(0);
    }
  }, [activeTab]);

  // Handle external trigger for new inspection (from "+ 새로운 점검" button click)
  useEffect(() => {
    if (newInspectionTrigger > 0) {
      setStatus('점검 전');
      setDistance(0.00);
      setSpeed(0.00);
      setBattery(100);
      setDefects([]);
      const now = new Date();
      const curTime = now.toTimeString().split(' ')[0];
      setLogs([
        { time: curTime, text: '신규 실시간 점검이 개시되었습니다. 관로 점검 준비 대기 상태.', type: 'info' },
        { time: curTime, text: '센서 교정 완료 및 구동 배터리 만충전 확인', type: 'success' }
      ]);
    }
  }, [newInspectionTrigger]);

  // Toggle Driving State ('로봇 주행' vs '로봇 정지')
  const handleStartInspection = async () => {
    setIsStartingSession(true);
    try {
      if (!USE_MOCK) {
        if (selectedRobotId === null || selectedOperatorId === null) {
          throw new Error('로봇 또는 운영자 목록이 비어 있어 세션을 생성할 수 없습니다.');
        }
        const session = await createSession({
          district_id: Number(import.meta.env.VITE_DEFAULT_DISTRICT_ID ?? 1),
          priority_score_id: Number(
            import.meta.env.VITE_DEFAULT_PRIORITY_SCORE_ID ?? 1,
          ),
          robot_id: selectedRobotId,
          approved_by: selectedOperatorId,
          mode: 'auto',
        });
        setActiveSessionId(getApiId(session));
      }

      const now = new Date();
      const autoTime = `${now.toISOString().slice(0, 10)} ${now.toTimeString().split(' ')[0]}`;
      setInspectionStartTime(autoTime);
      setDistance(0.00);
      setSpeed(USE_MOCK ? 0.18 : 0);
      setBattery(100);
      setDefects([]);
      setCompletedInspectionLogs([]);
      setStatus('점검 중');
      setShowSetupPopup(false);

      const curTime = now.toTimeString().split(' ')[0];
      setLogs([
        { time: curTime, text: `[${inspectionSection}] 실시간 탐사 주행을 시작합니다. (방향: ${inspectionDirection})`, type: 'success' },
        { time: curTime, text: `장비 매개변수 교정 완료: ${pipeType}`, type: 'info' }
      ]);
    } catch (error) {
      alert(error instanceof Error ? error.message : 'FastAPI 세션 생성에 실패했습니다.');
    } finally {
      setIsStartingSession(false);
    }
  };

  const handleToggleDrive = () => {
    if (status === '점검 중') {
      setStatus('점검 중지');
      addLog('로봇 정지 명령 수신 - 실시간 점검이 일시 중지되었습니다.', 'warn');
      setSpeed(0);
    } else {
      setStatus('점검 중');
      addLog('로봇 주행 구동 명령 수신 - 실시간 하수관로 검측을 재개합니다.', 'success');
      setSpeed(0.18);
    }
  };

  // Return to MH-22905
  const handleReturn = () => {
    setStatus('복귀 중');
    addLog(`로봇 원격 복귀 명령 수신 - 출발 맨홀(${startLocation}) 방향으로 회송 개시 (상태: 복귀 중)`, 'info');
  };

  // Close/End inspection ('점검 종료' -> '점검 전')
  const handleEndInspection = async () => {
    const now = new Date();
    const completionLog: InspectionLog = {
      time: now.toTimeString().split(' ')[0],
      text: '실시간 점검 완료 - 탐사 진행 로그를 보고서에 저장했습니다.',
      type: 'success'
    };
    setCompletedInspectionLogs([completionLog, ...logs]);
    setLogs([]);
    setStatus('점검 전');
    setSpeed(0.00);
    setShowResultPopup(true);

    if (!USE_MOCK && activeSessionId) {
      setCompletedSessionId(activeSessionId);
      try {
        await updateSession(activeSessionId, { status: 'completed' });
      } catch (error) {
        console.warn('FastAPI 세션 종료 처리 실패:', error);
      }
    }
    setActiveSessionId(null);
  };

  const handleSystemShutdown = () => {
    if (confirm('실시간 점검 시스템을 종료하고 메인 대시보드로 복귀하시겠습니까?')) {
      setStatus('점검 전');
      setDistance(0);
      setSpeed(0);
      onNavigateToReport();
    }
  };

  // Generate Report using dynamic defects
  const handleCreateReport = async () => {
    let nextRepId = `REP-${new Date().toISOString().slice(0, 10).replace(/-/g, '')}-${String(reportsCount + 1).padStart(3, '0')}`;
    if (!USE_MOCK) {
      if (completedSessionId === null) {
        throw new Error('완료된 API 세션을 찾을 수 없습니다.');
      }
      const report = await createReport(
        completedSessionId,
        `결함 ${defects.length}건, 주요 결함 ${defects.filter((d) => d.severity === 'critical').length}건`,
      );
      nextRepId = String(report.id);
    }
    
    const newReport: ReportMeta = {
      id: nextRepId,
      region: inspectionSection,
      robotName: robots.find((robot) => robot.id === selectedRobotId)
        ? `${robots.find((robot) => robot.id === selectedRobotId)!.name} (${robots.find((robot) => robot.id === selectedRobotId)!.model})`
        : '정보 없음',
      operatorName: operators.find((operator) => operator.id === selectedOperatorId)
        ? `${operators.find((operator) => operator.id === selectedOperatorId)!.name} (${operators.find((operator) => operator.id === selectedOperatorId)!.role})`
        : '정보 없음',
      date: new Date().toISOString().slice(0, 10),
      duration: '01:45:20',
      totalInspected: defects.length,
      criticalCount: defects.filter(d => d.severity === 'critical').length,
      healthScore: Math.max(60, +(100 - defects.length * 8.5).toFixed(1)),
      gradeZone: defects.length === 0 ? 'A등급' : defects.length <= 2 ? 'B등급' : 'C등급',
      inspectionLogs: completedInspectionLogs,
    };

    // Update the report ID of all live defects
    const updatedInsps = defects.map((d, index) => ({
      ...d,
      id: `INSP-${String(inspectionsCount + index + 1).padStart(3, '0')}`,
      reportId: nextRepId,
      location: d.location.includes('(주행 중)') ? `${startLocation} ~ (주행 ${distance.toFixed(0)}m 지점)` : d.location
    }));

    onAddReport(newReport, updatedInsps);
  };

  const currentDefects = status === '점검 전' ? [] : defects;

  const updateLiveInspection = (id: string, changes: Partial<InspectionItem>) => {
    setDefects((prev) => prev.map((item) => item.id === id ? { ...item, ...changes } : item));
    onUpdateInspection(id, changes);
  };

  // Dynamic pagination calculation
  const totalPages = Math.ceil(currentDefects.length / 3) || 1;
  const paginatedItems = currentDefects.slice((defectPage - 1) * 3, defectPage * 3);

  // Auto clamp page index
  useEffect(() => {
    if (defectPage > totalPages) {
      setDefectPage(totalPages);
    }
  }, [currentDefects.length, totalPages]);

  // Compute live statistics counts
  const typeCounts = currentDefects.reduce((acc, curr) => {
    let key = curr.defectType;
    if (key.includes('이음')) key = '이음부';
    else if (key.includes('균열')) key = '균열';
    else if (key.includes('퇴적')) key = '퇴적물';
    else if (key.includes('파손')) key = '파손';
    else if (key.includes('뿌리')) key = '뿌리침투';
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {} as Record<string, number>);

  return (
    <div className="flex flex-col lg:flex-row h-[calc(100vh-72px)] overflow-hidden bg-[#f9f9ff]">
      
      {/* 1. LEFT SIDEBAR: 실시간 점검 */}
      <aside className="w-full lg:w-[280px] bg-[#1e2433] text-white flex flex-col justify-between shrink-0 border-r border-[#151a26] shadow-xl">
        <div className="p-5 flex-1 overflow-y-auto space-y-6">
          <div className="flex items-center space-x-2 pb-4 mb-4 border-b border-[#2d3548]">
            <Radio className="w-5 h-5 text-[#4e81ee] animate-pulse" />
            <h2 className="text-[16px] font-black tracking-tight text-white">실시간 점검</h2>
          </div>

          {/* Parameters Table */}
          <div className="bg-[#151a26] rounded-lg border border-[#2d3548] overflow-hidden shadow-inner text-xs font-sans">
            <table className="w-full text-left">
              <tbody>
                <tr className="border-b border-[#2d3548]/50">
                  <td className="py-3 px-3 text-[#9ca3af] font-bold">점검 구간</td>
                  <td className="py-3 px-3 text-white font-bold text-right truncate max-w-[120px]" title={status === '점검 전' ? '정보 없음' : inspectionSection}>
                    {status === '점검 전' ? '정보 없음' : inspectionSection}
                  </td>
                </tr>
                <tr className="border-b border-[#2d3548]/50">
                  <td className="py-3 px-3 text-[#9ca3af] font-bold">관로 종류</td>
                  <td className="py-3 px-3 text-white font-sans font-bold text-right">
                    {status === '점검 전' ? '정보 없음' : pipeType}
                  </td>
                </tr>
                <tr className="border-b border-[#2d3548]/50">
                  <td className="py-3 px-3 text-[#9ca3af] font-bold">점검 방향</td>
                  <td className="py-3 px-3 text-white font-bold text-right">
                    {status === '점검 전' ? '정보 없음' : inspectionDirection}
                  </td>
                </tr>
                <tr className="border-b border-[#2d3548]/50">
                  <td className="py-3 px-3 text-[#9ca3af] font-bold">시작 지점</td>
                  <td className="py-3 px-3 text-white font-sans font-bold text-right">
                    {status === '점검 전' ? '정보 없음' : startLocation}
                  </td>
                </tr>
                <tr className="border-b border-[#2d3548]/50">
                  <td className="py-3 px-3 text-[#9ca3af] font-bold">실행 시간</td>
                  <td className="py-3 px-3 text-white font-sans font-bold text-right">{status === '점검 전' ? '정보 없음' : '01:45:20'}</td>
                </tr>
                <tr>
                  <td className="py-3 px-3 text-[#9ca3af] font-bold">점검 시작</td>
                  <td className="py-3 px-3 text-white font-sans text-xs font-bold text-right">
                    {status === '점검 전' ? '정보 없음' : inspectionStartTime}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          {/* Controls */}
          <div className="space-y-3 pt-2">
            {status === '점검 전' ? (
              <button
                onClick={() => setShowSetupPopup(true)}
                className="flex items-center justify-center space-x-2 py-4 w-full bg-[#00875a] hover:bg-[#006644] text-white rounded-xl text-sm font-black transition-all shadow-md hover:shadow-lg cursor-pointer border border-[#005c3d]"
              >
                <Play className="w-4 h-4 fill-current shrink-0" />
                <span>점검 시작</span>
              </button>
            ) : (
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 gap-2.5">
                  <button
                    onClick={handleToggleDrive}
                    disabled={status === '복귀 중'}
                    className={`flex items-center justify-center space-x-1.5 py-3 text-white rounded-lg text-xs font-bold transition-all shadow-md hover:shadow-lg cursor-pointer border ${
                      status === '점검 중'
                        ? 'bg-[#ba1a1a] hover:bg-[#93000a] border-[#a21212]'
                        : 'bg-[#00875a] hover:bg-[#006644] border-[#005c3d] disabled:opacity-50'
                    }`}
                  >
                    {status === '점검 중' ? (
                      // Circle Icon (동그라미)
                      <span className="w-2.5 h-2.5 rounded-full bg-white border border-white/20 mr-1 shrink-0 animate-ping" />
                    ) : (
                      // Triangle Icon (세모)
                      <Play className="w-3.5 h-3.5 fill-current shrink-0 mr-1" />
                    )}
                    <span>{status === '점검 중' ? '로봇 정지' : '로봇 주행'}</span>
                  </button>
                  
                  <button
                    onClick={handleReturn}
                    disabled={status === '복귀 중' || status === '복귀 완료'}
                    className="flex items-center justify-center space-x-1.5 py-3 bg-[#374151] hover:bg-[#4b5563] text-[#e5e7eb] disabled:opacity-50 rounded-lg text-xs font-bold transition-all border border-[#2e3748] cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5 mr-1" />
                    <span>로봇 복귀</span>
                  </button>
                </div>

                <button
                  onClick={handleOpenManualDefect}
                  disabled={isCapturing}
                  className="flex items-center justify-center space-x-1.5 py-3.5 w-full bg-[#0f458f] hover:bg-[#0a336c] text-white border border-[#0a2f64] rounded-lg text-xs font-black transition-all shadow-md cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5 mr-0.5" />
                  <span>{isCapturing ? '화면 저장 중...' : '수동 결함 추가'}</span>
                </button>
                
                <button
                  onClick={handleEndInspection}
                  className="flex items-center justify-center space-x-1.5 py-2 w-full text-[#ff6b6b] hover:text-[#ff3b3b] font-bold text-xs transition-colors mt-1 cursor-pointer"
                >
                  <Ban className="w-3.5 h-3.5 mr-0.5" />
                  <span>점검 종료</span>
                </button>
              </div>
            )}
          </div>

          {/* Hardware status */}
          <div className="space-y-3 pt-4 border-t border-[#2d3548]">
            <div className="flex items-center justify-between text-xs bg-[#151a26] py-3.5 px-4 rounded-lg border border-[#2d3548]/30">
              <span className="text-[#9ca3af] font-medium flex items-center gap-1.5">
                <span className="flex h-2.5 w-2.5 relative">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
                  <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-emerald-500"></span>
                </span>
                장비 상태
              </span>
              <span className="font-bold text-emerald-400 font-sans">정상</span>
            </div>

            <div className="flex items-center justify-between text-xs bg-[#151a26] py-3.5 px-4 rounded-lg border border-[#2d3548]/30">
              <span className="text-[#9ca3af] font-medium flex items-center gap-1.5">
                <Wifi className="w-4 h-4 text-[#4e81ee]" />
                통신 상태
              </span>
              <span className="font-bold text-[#4e81ee] font-sans">연결됨</span>
            </div>
          </div>
        </div>

        {/* System shutdown and Brand signature */}
        <div className="p-4 bg-[#151a26] border-t border-[#1a202d]">
          <button
            onClick={handleSystemShutdown}
            className="w-full py-2.5 bg-[#ba1a1a] hover:bg-[#a21212] text-white rounded-lg text-xs font-bold transition-all flex items-center justify-center space-x-1.5 shadow-sm cursor-pointer border border-[#8f1010]"
          >
            <Power className="w-3.5 h-3.5" />
            <span>시스템 종료</span>
          </button>
        </div>
      </aside>

      {/* 2. CENTER PANEL: CCTV Video Feed, Stats Rows, and Recent Defect Table */}
      <main className="flex-1 p-6 overflow-y-auto space-y-6 flex flex-col justify-between">
        
        <div className="space-y-4">
          {/* Header row with reactive status badge */}
          <div className="flex items-center justify-between">
            <h2 className="text-xl font-black text-[#1a1b20] tracking-tight">
              하수관로 실시간 점검
            </h2>
            
            <div className="flex items-center space-x-2">
              {status === '점검 중' && (
                <span className="inline-flex items-center gap-1 px-3 py-1 bg-emerald-50 text-emerald-700 font-bold text-xs rounded-md border border-emerald-200">
                  <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                  점검 중
                </span>
              )}
              {status === '점검 중지' && (
                <span className="inline-flex items-center gap-1 px-3 py-1 bg-amber-50 text-amber-700 font-bold text-xs rounded-md border border-amber-200">
                  <span className="w-2 h-2 rounded-full bg-amber-500" />
                  점검 중지
                </span>
              )}
              {status === '복귀 중' && (
                <span className="inline-flex items-center gap-1 px-3 py-1 bg-purple-50 text-purple-700 font-bold text-xs rounded-md border border-purple-200">
                  <span className="w-2 h-2 rounded-full bg-purple-500 animate-spin" />
                  복귀 중
                </span>
              )}
              {status === '복귀 완료' && (
                <span className="inline-flex items-center gap-1 px-3 py-1 bg-teal-50 text-teal-700 font-bold text-xs rounded-md border border-teal-200">
                  <span className="w-2 h-2 rounded-full bg-teal-500" />
                  복귀 완료
                </span>
              )}
              {status === '점검 전' && (
                <span className="inline-flex items-center gap-1 px-3 py-1 bg-slate-100 text-slate-600 font-bold text-xs rounded-md border border-slate-200">
                  <span className="w-2 h-2 rounded-full bg-slate-400" />
                  점검 전
                </span>
              )}
            </div>
          </div>

          {/* Main CCTV Player */}
          <div className="relative aspect-video w-full bg-[#121318] rounded-xl overflow-hidden border border-[#c3c6d3] shadow-lg group">
            <video
              ref={videoRef}
              src="/local-media/images/inner_video.mp4"
              className={`w-full h-full object-cover select-none ${status === '점검 전' ? 'invisible' : ''}`}
              playsInline
              preload="auto"
              onEnded={handleEndInspection}
            />

            <div className="absolute top-5 right-5 text-white text-[11px] font-mono text-right leading-relaxed bg-black/45 px-2.5 py-1.5 rounded-sm pointer-events-none">
              <p className="font-bold">{dateStr}</p>
              <p className="tracking-wider text-sm text-[#00ffcc]">{timeStr}</p>
            </div>

            <div className="absolute bottom-5 left-5 text-white text-xs font-mono leading-relaxed bg-black/50 p-3.5 rounded-md border-l-4 border-[#0f458f] pointer-events-none max-w-[280px]">
              <p className="font-black text-xs text-[#ffd54f] truncate">{status === '점검 전' ? '정보 없음' : inspectionSection}</p>
              <p className="text-[#a5b4fc] text-[10px] mt-0.5 truncate">
                {status === '점검 전' ? '정보 없음' : `${startLocation} ➔ ${inspectionDirection === '정방향' ? 'MH-22439' : 'MH-22905'}`}
              </p>
              <div className="flex items-center space-x-2.5 mt-1.5 pt-1.5 border-t border-white/20 text-[10px]">
                <span>DIR: {status === '점검 전' ? '정보 없음' : inspectionDirection}</span>
              </div>
            </div>

            <div className="absolute bottom-5 right-5 text-white text-right text-[10px] font-mono leading-relaxed bg-black/50 p-3.5 rounded-md pointer-events-none">
              <p>{status === '점검 전' ? '정보 없음' : pipeType} / 정면</p>
              <p className="text-[#00ffcc] font-bold text-xs mt-1">SPD: {speed.toFixed(2)} m/s</p>
            </div>

            <div className="absolute inset-0 pointer-events-none border-2 border-[#0f458f]/10" />
            
          </div>

          {/* Three Info Cards below CCTV */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            
            <div className="bg-white p-4 rounded-xl border border-[#c3c6d3] shadow-2xs space-y-2.5">
              <div className="flex justify-between items-center">
                <span className="text-xs font-bold text-[#737782]">점검 진행률</span>
                <span className="text-[17px] font-extrabold text-[#0f458f]">
                  {((distance / 120.0) * 100).toFixed(1)}%
                </span>
              </div>
              
              <div className="w-full bg-[#ededf4] h-2.5 rounded-full overflow-hidden">
                <div className="bg-[#0f458f] h-full rounded-full transition-all duration-500" style={{ width: `${Math.min(100, (distance / 120.0) * 100)}%` }} />
              </div>
              
            </div>

            <div className="bg-white p-4 rounded-xl border border-[#c3c6d3] shadow-2xs space-y-2">
              <div className="flex justify-between items-center">
                <span className="text-xs font-bold text-[#737782]">결함 통계</span>
                <span className="text-[14px] font-bold text-[#1a1b20]">
                  <span className="text-red-600 font-extrabold text-base mr-1">{currentDefects.length}</span>건 발견됨
                </span>
              </div>
              
              <div className="flex flex-wrap gap-1.5 pt-1">
                {currentDefects.length === 0 ? (
                  <span className="text-[11px] text-[#737782] font-semibold italic">현재 검출된 결함 없음</span>
                ) : (
                  Object.entries(typeCounts).map(([type, count]) => (
                    <span key={type} className="px-2 py-1 bg-[#f3f3fa] text-[11px] font-bold text-[#434751] rounded-md border border-slate-200">
                      {type} <span className="text-[#0f458f] font-extrabold">{count}</span>
                    </span>
                  ))
                )}
              </div>
            </div>

            <div className="bg-white p-4 rounded-xl border border-[#c3c6d3] shadow-2xs">
              <span className="text-xs font-bold text-[#737782] block mb-2">환경 및 장비</span>
              
              <div className="space-y-1.5 text-xs">
                <div className="flex justify-between">
                  <span className="text-[#737782] font-medium">속도</span>
                  <span className="font-mono font-bold text-[#1a1b20]">{speed.toFixed(2)} m/s</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#737782] font-medium">배터리</span>
                  <span className="font-mono font-bold text-[#1a1b20]">{battery}%</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#737782] font-medium">지연</span>
                  <span className="font-mono font-bold text-[#0f458f]">{latency}ms</span>
                </div>
              </div>
            </div>

          </div>
        </div>

        {/* 3. 최근 발견 결함 Table (Paginated 1, 2, 3) */}
        <div className="bg-white rounded-xl border border-[#c3c6d3] p-4 shadow-sm mt-4">
          <h3 className="text-sm font-black text-[#1a1b20] mb-3 flex items-center justify-between border-l-4 border-[#0f458f] pl-2">
            <span className="flex items-center gap-1.5">
              <Sliders className="w-4.5 h-4.5 text-[#0f458f]" />
              <span>최근 발견 결함</span>
            </span>
            <span className="text-xs font-bold text-[#737782]">실시간 데이터 동기화 완료</span>
          </h3>

          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead>
                <tr className="bg-[#f3f3fa] border-b border-[#c3c6d3] text-[#737782] h-10">
                  <th className="px-4 font-bold text-[#1a1b20]">번호</th>
                  <th className="px-4 font-bold text-[#1a1b20]">발견 시각</th>
                  <th className="px-4 font-bold text-[#1a1b20]">위치</th>
                  <th className="px-4 font-bold text-[#1a1b20]">종류</th>
                  <th className="px-4 font-bold text-[#1a1b20]">등급</th>
                  <th className="px-4 font-bold text-[#1a1b20]">상태</th>
                  <th className="px-4 font-bold text-[#1a1b20] text-center">상세</th>
                </tr>
              </thead>
              <tbody>
                {paginatedItems.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-[#737782] font-semibold bg-white">
                      검출된 결함이 없거나 점검 시작 전입니다. (결함 통계 0건)
                    </td>
                  </tr>
                ) : (
                  paginatedItems.map((item, idx) => {
                    const globalIdx = (defectPage - 1) * 3 + idx + 1;
                    const isCritical = item.severity === 'critical';
                    
                    // Calculate dynamic distance for list
                    const displayDist = item.id === 'INSP-001' ? '41.70 m' : item.id === 'INSP-002' ? '35.42 m' : item.id === 'INSP-003' ? '27.15 m' : `${(30 + globalIdx * 8.4).toFixed(2)} m`;

                    return (
                      <tr key={item.id} className="border-b border-[#ededf4] hover:bg-[#f9f9ff] h-11 transition-colors">
                        <td className="px-4 font-mono font-bold text-[#434751]">{globalIdx}</td>
                        <td className="px-4 font-mono text-[#737782]">{item.time}</td>
                        <td className="px-4 font-mono font-extrabold text-[#1a1b20]">{displayDist}</td>
                        <td className="px-4 font-bold text-[#1a1b20]">{item.defectType}</td>
                        <td className={`px-4 font-black ${isCritical ? 'text-[#ba1a1a]' : 'text-slate-600'}`}>
                          {isCritical ? '1등급' : '2등급'}
                        </td>
                        <td className="px-4">
                          <select
                            value={STATUS_OPTIONS.includes(item.status as typeof STATUS_OPTIONS[number]) ? item.status : '검토 필요'}
                            onChange={(event) => updateLiveInspection(item.id, { status: event.target.value })}
                            className="px-2 py-1 text-[10px] font-bold rounded-md border border-[#c3c6d3] bg-white text-[#434751] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                          >
                            {STATUS_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
                          </select>
                        </td>
                        <td className="px-4 text-center">
                          <button
                            onClick={() => onViewDefect(item)}
                            className="p-1 text-[#737782] hover:text-[#0f458f] transition-colors inline-flex justify-center items-center cursor-pointer"
                            title="상세 진단 팝업 열기"
                          >
                            <Eye className="w-4 h-4 stroke-[2.5]" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {/* Center defect table pagination selector (1, 2, 3) */}
          <div className="flex justify-between items-center mt-3 pt-3 border-t border-slate-100">
            <span className="text-[11px] text-[#737782] font-semibold">
              전체 {currentDefects.length}건 중 {currentDefects.length === 0 ? 0 : (defectPage - 1) * 3 + 1}-{Math.min(currentDefects.length, defectPage * 3)}건 표시
            </span>
            <div className="flex space-x-1.5 items-center">
              <button
                onClick={() => setDefectPage(1)}
                disabled={defectPage === 1}
                className="w-7 h-7 flex items-center justify-center rounded-md font-bold text-xs border bg-white text-[#434751] border-[#c3c6d3] hover:bg-[#f3f3fa] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
                title="첫 페이지"
              >
                «
              </button>
              <button
                onClick={() => setDefectPage((p) => Math.max(1, p - 1))}
                disabled={defectPage === 1}
                className="w-7 h-7 flex items-center justify-center rounded-md font-bold text-xs border bg-white text-[#434751] border-[#c3c6d3] hover:bg-[#f3f3fa] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
                title="이전 페이지"
              >
                ‹
              </button>
              {Array.from({ length: totalPages }).map((_, i) => {
                const p = i + 1;
                return (
                  <button
                    key={p}
                    onClick={() => setDefectPage(p)}
                    className={`w-7 h-7 flex items-center justify-center rounded-md font-bold text-xs border transition-all cursor-pointer ${
                      defectPage === p
                        ? 'bg-[#0f458f] text-white border-[#0f458f]'
                        : 'bg-white text-[#434751] border-[#c3c6d3] hover:bg-[#f3f3fa]'
                    }`}
                  >
                    {p}
                  </button>
                );
              })}
              <button
                onClick={() => setDefectPage((p) => Math.min(totalPages, p + 1))}
                disabled={defectPage === totalPages}
                className="w-7 h-7 flex items-center justify-center rounded-md font-bold text-xs border bg-white text-[#434751] border-[#c3c6d3] hover:bg-[#f3f3fa] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
                title="다음 페이지"
              >
                ›
              </button>
              <button
                onClick={() => setDefectPage(totalPages)}
                disabled={defectPage === totalPages}
                className="w-7 h-7 flex items-center justify-center rounded-md font-bold text-xs border bg-white text-[#434751] border-[#c3c6d3] hover:bg-[#f3f3fa] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
                title="마지막 페이지"
              >
                »
              </button>
            </div>
          </div>
        </div>

      </main>

      {/* 3. RIGHT SIDEBAR: AI 진행 상황 & AI 진행 상황 로그 */}
      <aside className="w-full lg:w-[280px] bg-white border-l border-[#c3c6d3] p-5 shrink-0 flex flex-col justify-between">
        <div className="space-y-5 flex-1 overflow-y-auto">
          
          <div className="flex items-center justify-between pb-3 border-b border-[#e2e2e9]">
            <div className="flex items-center space-x-1.5">
              <Activity className="w-4.5 h-4.5 text-[#0f458f]" />
              <h2 className="text-[14px] font-black text-[#1a1b20]">AI 진행 상황</h2>
            </div>
            <Info className="w-4 h-4 text-[#737782] cursor-pointer hover:text-[#1a1b20]" />
          </div>

          {/* Real-time driving log */}
          <div className="space-y-3 pt-2">
            <div className="relative border-l border-dashed border-[#c3c6d3] ml-2 pl-4 space-y-4">
              {logs.map((log, index) => {
                let dotBg = 'bg-blue-500';
                if (log.type === 'alert') dotBg = 'bg-red-600 shadow-[0_0_4px_#ef4444]';
                else if (log.type === 'warn') dotBg = 'bg-amber-500';
                else if (log.type === 'success') dotBg = 'bg-[#00e676] shadow-[0_0_4px_#00e676]';
                
                return (
                  <div key={index} className="relative transition-all duration-300">
                    <span className={`absolute -left-[20.5px] top-1 flex h-2.5 w-2.5 rounded-full border border-white ${dotBg}`} />
                    <div className="text-xs">
                      <p className={`font-mono text-[10px] font-extrabold ${
                        log.type === 'alert' ? 'text-red-600' : log.type === 'warn' ? 'text-amber-500' : log.type === 'success' ? 'text-emerald-500' : 'text-blue-500'
                      }`}>
                        {log.time}
                      </p>
                      <p className="font-bold text-[#434751] mt-0.5 leading-relaxed">{log.text}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

      </aside>

      {/* 4. Real-time Final Inspection Result Modal */}
      {showResultPopup && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs">
          <div className="bg-white rounded-2xl p-6 max-w-md w-full border border-[#c3c6d3] shadow-2xl space-y-5 animate-in fade-in zoom-in-95 duration-200">
            <div className="flex items-center space-x-3 text-emerald-600 border-b border-slate-100 pb-3">
              <CheckCircle2 className="w-6 h-6 stroke-[2.5]" />
              <h3 className="text-lg font-black text-[#1a1b20]">실시간 점검 완료 보고</h3>
            </div>

            <div className="space-y-3.5 text-xs">
              <p className="text-[#434751] leading-relaxed">
                관로의 실시간 탐사 주행이 안전하게 종료되었습니다. 판독된 진단 데이터 요약은 다음과 같습니다:
              </p>

              <div className="bg-[#f3f3fa] rounded-xl p-4 border border-[#c3c6d3]/45 space-y-2.5 font-semibold">
                <div className="flex justify-between">
                  <span className="text-[#737782]">점검 구역</span>
                  <span className="text-[#1a1b20] font-bold max-w-[180px] truncate">{inspectionSection}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#737782]">최종 주행 거리</span>
                  <span className="text-[#0f458f] font-bold font-mono">{distance.toFixed(2)} m</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#737782]">발견 결함 수</span>
                  <span className="text-red-600 font-extrabold">{defects.length} 건 (심각 {defects.filter(d => d.severity === 'critical').length}, 주의 {defects.filter(d => d.severity === 'warning').length})</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#737782]">잔여 배터리</span>
                  <span className="text-[#1a1b20] font-mono">{battery}%</span>
                </div>
              </div>
            </div>

            <div className="flex gap-2.5 pt-2">
              <button
                onClick={() => {
                  // Reset simulation for a brand new run!
                  setDistance(0.00);
                  setBattery(100);
                  setStatus('점검 전');
                  setDefects([]);
                  setShowResultPopup(false);
                  const now = new Date();
                  const curTime = now.toTimeString().split(' ')[0];
                  setLogs([
                    { time: curTime, text: '신규 점검 작업이 리셋되어 대기 모드로 전환되었습니다.', type: 'info' }
                  ]);
                }}
                className="flex-1 py-3 bg-white hover:bg-slate-50 border border-[#c3c6d3] text-xs font-bold text-[#434751] rounded-lg transition-all text-center cursor-pointer"
              >
                새로운 점검 시작
              </button>
              <button
                onClick={async () => {
                  try {
                    await handleCreateReport();
                  } catch (error) {
                    alert(error instanceof Error ? error.message : '보고서 생성에 실패했습니다.');
                    return;
                  }
                  // Reset state completely when clicking generate report as well
                  setDistance(0.00);
                  setBattery(100);
                  setStatus('점검 전');
                  setDefects([]);
                  setShowResultPopup(false);
                  onNavigateToReport();
                }}
                className="flex-1 py-3 bg-[#0f458f] hover:bg-[#0a336c] text-xs font-black text-white rounded-lg transition-all shadow-md text-center cursor-pointer"
              >
                보고서 생성
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 5. Inspection Setup Modal (점검 시작 팝업) */}
      {showSetupPopup && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs">
          <div className="bg-white rounded-2xl p-6 max-w-md w-full border border-[#c3c6d3] shadow-2xl space-y-4 animate-in fade-in zoom-in-95 duration-200">
            <div className="flex justify-between items-center border-b border-slate-100 pb-3">
              <h3 className="text-base font-black text-[#1a1b20] flex items-center gap-1.5">
                <Sliders className="w-5 h-5 text-[#0f458f]" />
                <span>점검 기본 설정</span>
              </h3>
              <button
                onClick={() => setShowSetupPopup(false)}
                className="p-1 text-[#737782] hover:text-[#1a1b20]"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="space-y-3.5 text-xs">
              <div className="space-y-1">
                <label className="block font-black text-[#434751]">점검 구간명</label>
                <input
                  type="text"
                  value={inspectionSection}
                  onChange={(e) => setInspectionSection(e.target.value)}
                  className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                />
              </div>

              {!USE_MOCK && (
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <label className="block font-black text-[#434751]">점검 로봇</label>
                    <select
                      value={selectedRobotId ?? ''}
                      onChange={(event) => setSelectedRobotId(Number(event.target.value))}
                      className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                    >
                      {robots.map((robot) => (
                        <option key={robot.id} value={robot.id}>
                          {robot.name} ({robot.model})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="space-y-1">
                    <label className="block font-black text-[#434751]">승인 운영자</label>
                    <select
                      value={selectedOperatorId ?? ''}
                      onChange={(event) => setSelectedOperatorId(Number(event.target.value))}
                      className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                    >
                      {operators.map((operator) => (
                        <option key={operator.id} value={operator.id}>
                          {operator.name} ({operator.role})
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="block font-black text-[#434751]">관로 종류</label>
                  <input
                    type="text"
                    value={pipeType}
                    onChange={(e) => setPipeType(e.target.value)}
                    className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                  />
                </div>

                <div className="space-y-1">
                  <label className="block font-black text-[#434751]">점검 방향</label>
                  <select
                    value={inspectionDirection}
                    onChange={(e) => setInspectionDirection(e.target.value)}
                    className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                  >
                    <option value="정방향">정방향 (➔)</option>
                    <option value="역방향">역방향 ( can't reverse )</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="block font-black text-[#434751]">시작 지점 (맨홀)</label>
                  <input
                    type="text"
                    value={startLocation}
                    onChange={(e) => setStartLocation(e.target.value)}
                    className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                  />
                </div>

                <div className="space-y-1">
                  <label className="block font-black text-[#434751]">설정 시간 (자동)</label>
                  <input
                    type="text"
                    readOnly
                    value={`${new Date().toISOString().slice(0, 10)} ${new Date().toTimeString().split(' ')[0]}`}
                    className="w-full px-3 py-2.5 bg-slate-100 border border-[#c3c6d3] rounded-lg font-bold text-[#737782] cursor-not-allowed select-none"
                  />
                </div>
              </div>
            </div>

            <div className="flex gap-2.5 pt-3 border-t border-slate-100">
              <button
                onClick={() => setShowSetupPopup(false)}
                className="flex-1 py-3 bg-white hover:bg-slate-50 border border-[#c3c6d3] text-xs font-bold text-[#434751] rounded-lg transition-all"
              >
                취소
              </button>
              <button
                onClick={handleStartInspection}
                disabled={isStartingSession}
                className="flex-1 py-3 bg-[#0f458f] hover:bg-[#0a336c] text-xs font-black text-white rounded-lg transition-all shadow-md"
              >
                {isStartingSession ? 'FastAPI 세션 생성 중...' : '설정 완료 및 점검 시작'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 6. Manual Defect Add Modal (수동 결함 추가 팝업) */}
      {showManualAddPopup && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs">
          <div className="bg-white rounded-2xl p-6 max-w-sm w-full border border-[#c3c6d3] shadow-2xl space-y-4 animate-in fade-in zoom-in-95 duration-200">
            <div className="flex justify-between items-center border-b border-slate-100 pb-3">
              <h3 className="text-base font-black text-[#1a1b20] flex items-center gap-1.5">
                <Plus className="w-5 h-5 text-[#0f458f]" />
                <span>수동 결함 직접 추가</span>
              </h3>
              <button
                onClick={() => setShowManualAddPopup(false)}
                className="p-1 text-[#737782] hover:text-[#1a1b20]"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="space-y-3.5 text-xs">
              <div className="space-y-1">
                <label className="block font-black text-[#434751]">결함 종류 선택</label>
                <select
                  value={manualDefectType}
                  onChange={(e) => setManualDefectType(e.target.value)}
                  className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                >
                  <option value="균열">균열</option>
                  <option value="표면손상">표면손상</option>
                  <option value="막힘">막힘</option>
                </select>
              </div>

              <div className="space-y-1">
                <label className="block font-black text-[#434751]">결함 심각도 등급</label>
                <select
                  value={manualSeverity}
                  onChange={(e) => setManualSeverity(e.target.value)}
                  className="w-full px-3 py-2.5 bg-[#f3f3fa] border border-[#c3c6d3] rounded-lg font-bold text-[#1a1b20] focus:outline-none focus:ring-2 focus:ring-[#0f458f]"
                >
                  <option value="critical">1등급 (심각)</option>
                  <option value="warning">2등급 (주의)</option>
                </select>
              </div>

              <div className="space-y-1">
                <label className="block font-black text-[#434751]">현재 발견 위치</label>
                <input
                  type="text"
                  readOnly
                  value={`${manualDefectDistance.toFixed(2)} m (기록 시점 고정)`}
                  className="w-full px-3 py-2.5 bg-slate-100 border border-[#c3c6d3] rounded-lg font-bold text-[#737782] cursor-not-allowed select-none"
                />
              </div>
            </div>

            <div className="flex gap-2.5 pt-3 border-t border-slate-100">
              <button
                onClick={() => setShowManualAddPopup(false)}
                className="flex-1 py-3 bg-white hover:bg-slate-50 border border-[#c3c6d3] text-xs font-bold text-[#434751] rounded-lg transition-all"
              >
                취소
              </button>
              <button
                onClick={async () => {
                  const now = new Date();
                  const nowTime = now.toTimeString().split(' ')[0];
                  let newId = `INSP-M${String(defects.length + 1).padStart(3, '0')}`;

                  if (!USE_MOCK) {
                    if (activeSessionId === null) {
                      alert('활성 점검 세션이 없어 결함을 저장할 수 없습니다.');
                      return;
                    }
                    try {
                      const defectType = manualDefectType === '균열'
                        ? 'CRACK'
                        : manualDefectType === '막힘'
                        ? 'BLOCKAGE'
                        : 'SURFACE_DAMAGE';
                      const created = await createCaptureDefect(activeSessionId, {
                        defect_type: defectType,
                        severity: manualSeverity,
                        confidence: 1,
                        blockage_ratio: manualDefectType === '막힘' ? 1 : 0,
                        approx_position_m: manualDefectDistance,
                        snapshot_path: manualCaptureUrl,
                        detected_at: now.toISOString(),
                      });
                      newId = String(created.id);
                    } catch (error) {
                      alert(error instanceof Error ? error.message : '결함 저장에 실패했습니다.');
                      return;
                    }
                  }
                  
                  const manualItem: InspectionItem = {
                    id: newId,
                    defectType: manualDefectType,
                    severity: manualSeverity as 'critical' | 'warning',
                    date: now.toISOString().slice(0, 10),
                    time: nowTime,
                    location: `${startLocation} ~ (주행 ${manualDefectDistance.toFixed(1)}m 지점)`,
                    imageUrl: manualCaptureUrl,
                    reportId: 'REP-LIVE-PENDING',
                    confidence: 100,
                    aiModel: '수동 검출 (현장 작업자 직접 기록)',
                    status: '검토 필요',
                    coordinates: '37.4624, 126.8268',
                    camId: 'SW-LIVE-01',
                    originalImageId: `#MANUAL_${Date.now().toString().slice(-5)}`,
                    recommendation: `작업자 현장 점검 소견: ${manualDefectType} 관찰됨. 즉각 정밀 내시 및 기계적 보강 판단 필요.`,
                    timeline: [
                      {
                        id: `${newId}-BEFORE`, time: nowTime, title: '이상 징후 접근',
                        desc: '작업자가 이상 징후를 확인하여 감속 후 화면을 관찰했습니다.',
                        distance: Math.max(0, manualDefectDistance - 0.4), iconType: 'normal'
                      },
                      {
                        id: `${newId}-CAPTURE`, time: nowTime, title: `${manualDefectType} 수동 포착`,
                        desc: '현재 화면을 결함 이미지로 기록했습니다.',
                        distance: manualDefectDistance, iconType: 'capture'
                      },
                      {
                        id: `${newId}-AFTER`, time: nowTime, title: '결함 구간 통과',
                        desc: '결함 기록을 마치고 안전 경로로 탐사 주행을 이어갔습니다.',
                        distance: manualDefectDistance + 0.4, iconType: 'normal'
                      }
                    ]
                  };

                  setDefects(prev => [manualItem, ...prev]);
                  addLog(`[수동결함 추가] ${manualDefectType} 검측 (${manualDefectDistance.toFixed(2)}m) - 작업자 직접 입력`, 'alert');
                  setShowManualAddPopup(false);
                }}
                className="flex-1 py-3 bg-[#0f458f] hover:bg-[#0a336c] text-xs font-black text-white rounded-lg transition-all shadow-md"
              >
                결함 추가 완료
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );
}
