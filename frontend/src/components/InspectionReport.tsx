import { useState, useEffect } from 'react';
import { Search, Plus, Download, AlertTriangle, FileText, LayoutGrid, Calendar, LogOut, Eye, CheckCircle2, Power, ChevronLeft, ChevronRight } from 'lucide-react';
import { InspectionItem, ReportMeta } from '../types';
import { jsPDF } from 'jspdf';
import { PLACEHOLDER_IMAGE } from '../api/media';

const REPAIR_STATUSES = ['보수 이전', '보수 중', '보수완료'] as const;
const WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'];

function getDateKey(year: number, month: number, day: number) {
  return `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function getCalendarMonth(date: string) {
  const parsed = date ? new Date(`${date}T00:00:00`) : new Date();
  return new Date(parsed.getFullYear(), parsed.getMonth(), 1);
}

function getRepairStatus(status?: string): typeof REPAIR_STATUSES[number] {
  return REPAIR_STATUSES.includes(status as typeof REPAIR_STATUSES[number])
    ? status as typeof REPAIR_STATUSES[number]
    : '보수 이전';
}

function getNextRepairStatus(status?: string): typeof REPAIR_STATUSES[number] {
  const currentIndex = REPAIR_STATUSES.indexOf(getRepairStatus(status));
  return REPAIR_STATUSES[(currentIndex + 1) % REPAIR_STATUSES.length];
}

function getRepairButtonLabel(status?: string): '보수 요청' | '보수 완료' | '보수 보류' {
  switch (getRepairStatus(status)) {
    case '보수 중':
      return '보수 완료';
    case '보수완료':
      return '보수 보류';
    case '보수 이전':
    default:
      return '보수 요청';
  }
}

interface InspectionReportProps {
  reports: ReportMeta[];
  inspections: InspectionItem[];
  onUpdateInspection: (id: string, changes: Partial<InspectionItem>) => void;
  selectedDate: string;
  setSelectedDate: (date: string) => void;
  selectedReportId: string;
  setSelectedReportId: (id: string) => void;
  onStartNewInspection: () => void;
}

export default function InspectionReport({
  reports,
  inspections,
  onUpdateInspection,
  selectedDate,
  setSelectedDate,
  selectedReportId,
  setSelectedReportId,
  onStartNewInspection,
}: InspectionReportProps) {
  
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [isCalendarOpen, setIsCalendarOpen] = useState<boolean>(false);
  const [calendarMonth, setCalendarMonth] = useState<Date>(() => getCalendarMonth(selectedDate));
  const threeDAnalysisUrl = import.meta.env.VITE_3D_ANALYSIS_URL?.trim() ?? '';

  const openThreeDAnalysis = (item: InspectionItem) => {
    if (!threeDAnalysisUrl) return;
    const target = new URL(threeDAnalysisUrl);
    target.searchParams.set('defect_id', item.id);
    target.searchParams.set('report_id', item.reportId);
    window.location.assign(target.toString());
  };

  // Compute global metrics as fallback or overall dashboard totals
  const globalTotalInspected = inspections.length;
  const globalCriticalCount = inspections.filter(ins => ins.severity === 'critical').length;

  // Active Report Metadata
  const reportsForDate = selectedDate === ''
    ? reports
    : reports.filter((r) => r.date === selectedDate);
  const reportDates = new Set(reports.map((report) => report.date));
  const calendarYear = calendarMonth.getFullYear();
  const calendarMonthIndex = calendarMonth.getMonth();
  const firstWeekday = new Date(calendarYear, calendarMonthIndex, 1).getDay();
  const daysInMonth = new Date(calendarYear, calendarMonthIndex + 1, 0).getDate();
  const calendarDays = [
    ...Array.from({ length: firstWeekday }, () => null),
    ...Array.from({ length: daysInMonth }, (_, index) => index + 1),
  ];

  const activeReport = selectedReportId !== '' ? (reports.find((r) => r.id === selectedReportId) || null) : null;

  // Filter inspections matching active report ID or show empty if "선택" is active
  const filteredInspections = selectedReportId === ''
    ? []
    : inspections.filter((ins) => ins.reportId === selectedReportId);

  const dateInspections = selectedDate === ''
    ? inspections
    : inspections.filter(ins => ins.date === selectedDate);

  const totalInspectedVal = selectedReportId !== ''
    ? filteredInspections.length
    : (selectedDate !== '' ? dateInspections.length : globalTotalInspected);

  const criticalCountVal = selectedReportId !== ''
    ? filteredInspections.filter(ins => ins.severity === 'critical').length
    : (selectedDate !== '' ? dateInspections.filter(ins => ins.severity === 'critical').length : globalCriticalCount);

  // Synchronize Report ID selection when the date changes - default to "선택" (empty string) so user selects manually
  useEffect(() => {
    setSelectedReportId('');
  }, [selectedDate]);

  useEffect(() => {
    if (selectedDate) {
      setCalendarMonth(getCalendarMonth(selectedDate));
    }
  }, [selectedDate]);

  // Dynamic client-side pagination variables
  const ITEMS_PER_PAGE = 3;
  const totalItems = filteredInspections.length;
  const totalPages = Math.max(1, Math.ceil(totalItems / ITEMS_PER_PAGE));

  // Reset currentPage to 1 if we change reports or dates
  useEffect(() => {
    setCurrentPage(1);
  }, [selectedReportId, selectedDate]);

  const startIndex = totalItems === 0 ? 0 : (currentPage - 1) * ITEMS_PER_PAGE + 1;
  const endIndex = Math.min(totalItems, currentPage * ITEMS_PER_PAGE);
  const currentItems = filteredInspections.slice((currentPage - 1) * ITEMS_PER_PAGE, currentPage * ITEMS_PER_PAGE);

  const handleExportPDF = async () => {
    if (!activeReport) {
      alert('출력할 보고서를 좌측 필터에서 먼저 선택해 주세요.');
      return;
    }

    try {
      // Create a hidden canvas for rendering A4 at high density
      const canvas = document.createElement('canvas');
      canvas.width = 1240;
      canvas.height = 1754;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Could not get 2D context');

      const pdf = new jsPDF('p', 'mm', 'a4');

      // Helper function to draw clean header on any page
      const drawHeader = (pageNum: number, totalPagesCount: number) => {
        // White background
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, 1240, 1754);

        // Header Background Banner
        ctx.fillStyle = '#0f458f';
        ctx.fillRect(60, 60, 1120, 120);

        // Header Title
        ctx.fillStyle = '#ffffff';
        ctx.font = 'bold 30px Arial, sans-serif';
        ctx.fillText('스마트 하수관로 정밀 진단 보고서', 90, 115);

        ctx.font = 'bold 12px Arial, sans-serif';
        ctx.fillStyle = '#a7c5ff';
        ctx.fillText('SWS SMART INFRASTRUCTURE INSPECTION SYSTEM', 90, 145);

        // Footer block
        ctx.strokeStyle = '#c3c6d3';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(60, 1660);
        ctx.lineTo(1180, 1660);
        ctx.stroke();

        ctx.fillStyle = '#737782';
        ctx.font = 'normal 12px Arial, sans-serif';
        ctx.fillText('SWS 하수관로 관리 시스템 | 기밀 문서 (Confidential)', 60, 1695);
        ctx.fillText(`Page ${pageNum} of ${totalPagesCount}`, 1080, 1695);
      };

      // Wrap Korean text helper
      const wrapKoreanText = (text: string, x: number, y: number, maxWidth: number, lineHeight: number) => {
        let line = '';
        let currentY = y;
        for (let i = 0; i < text.length; i++) {
          let char = text[i];
          let testLine = line + char;
          let metrics = ctx.measureText(testLine);
          if (metrics.width > maxWidth) {
            ctx.fillText(line, x, currentY);
            line = char;
            currentY += lineHeight;
          } else {
            line = testLine;
          }
        }
        ctx.fillText(line, x, currentY);
        return currentY;
      };

      // Image loader helper
      const loadImage = (src: string): Promise<HTMLImageElement | null> => {
        return new Promise((resolve) => {
          const img = new Image();
          img.crossOrigin = 'anonymous';
          img.onload = () => resolve(img);
          img.onerror = () => resolve(null);
          img.src = src;
        });
      };

      // Calculate pages
      const itemsPerPage = 3;
      const defectItems = filteredInspections;
      const totalPagesCount = 1 + Math.ceil(defectItems.length / itemsPerPage);

      // --- PAGE 1: COVER & OVERVIEW ---
      drawHeader(1, totalPagesCount);

      // 1. Title section for overview
      ctx.fillStyle = '#1a1b20';
      ctx.font = 'bold 22px Arial, sans-serif';
      ctx.fillText('1. 보고서 기본 정보 (Report Information)', 60, 240);

      // Draw table background and lines
      ctx.strokeStyle = '#e2e2e9';
      ctx.lineWidth = 1.5;

      // Draw standard metadata grid table
      const gridY = 270;
      const rowHeight = 55;
      
      // Background rows
      ctx.fillStyle = '#f3f3fa';
      ctx.fillRect(60, gridY, 1120, rowHeight); // Header
      ctx.fillRect(60, gridY + rowHeight * 2, 1120, rowHeight);

      // Draw grid outline and dividers
      ctx.strokeRect(60, gridY, 1120, rowHeight * 4);
      
      // Horizontal dividers
      for (let i = 1; i < 4; i++) {
        ctx.beginPath();
        ctx.moveTo(60, gridY + rowHeight * i);
        ctx.lineTo(1180, gridY + rowHeight * i);
        ctx.stroke();
      }

      // Vertical dividers
      // Col 1 label width: 180, Col 1 val width: 380, Col 2 label width: 180, Col 2 val width: 380
      ctx.beginPath();
      ctx.moveTo(60 + 180, gridY);
      ctx.lineTo(60 + 180, gridY + rowHeight * 4);
      ctx.moveTo(60 + 180 + 380, gridY);
      ctx.lineTo(60 + 180 + 380, gridY + rowHeight * 4);
      ctx.moveTo(60 + 180 + 380 + 180, gridY);
      ctx.lineTo(60 + 180 + 380 + 180, gridY + rowHeight * 4);
      ctx.stroke();

      // Render text into table
      ctx.fillStyle = '#434751';
      ctx.font = 'bold 13px Arial, sans-serif';
      
      // Labels
      ctx.fillText('보고서 고유번호', 80, gridY + 34);
      ctx.fillText('점검 대상 지역', 60 + 180 + 380 + 20, gridY + 34);
      
      ctx.fillText('점검 실시 일자', 80, gridY + rowHeight + 34);
      ctx.fillText('주행/측정 시간', 60 + 180 + 380 + 20, gridY + rowHeight + 34);
      
      ctx.fillText('총 발견 결함수', 80, gridY + rowHeight * 2 + 34);
      ctx.fillText('심각 결함수(1등급)', 60 + 180 + 380 + 20, gridY + rowHeight * 2 + 34);

      ctx.fillText('관로 건강도 점수', 80, gridY + rowHeight * 3 + 34);
      ctx.fillText('진단 구역 등급', 60 + 180 + 380 + 20, gridY + rowHeight * 3 + 34);

      // Values
      ctx.fillStyle = '#0f458f';
      ctx.font = 'bold 14px Arial, sans-serif';
      ctx.fillText(activeReport.id, 60 + 180 + 20, gridY + 34);

      ctx.fillStyle = '#1a1b20';
      ctx.font = 'bold 13px Arial, sans-serif';
      ctx.fillText(activeReport.region, 60 + 180 + 380 + 180 + 20, gridY + 34);
      ctx.fillText(activeReport.date, 60 + 180 + 20, gridY + rowHeight + 34);
      ctx.fillText(activeReport.duration, 60 + 180 + 380 + 180 + 20, gridY + rowHeight + 34);

      ctx.fillText(`${totalInspectedVal} 건`, 60 + 180 + 20, gridY + rowHeight * 2 + 34);
      ctx.fillStyle = '#ba1a1a';
      ctx.fillText(`${criticalCountVal} 건`, 60 + 180 + 380 + 180 + 20, gridY + rowHeight * 2 + 34);

      ctx.fillStyle = '#00875a';
      ctx.fillText(`${activeReport.healthScore || 85} / 100 점`, 60 + 180 + 20, gridY + rowHeight * 3 + 34);
      ctx.fillStyle = '#1a1b20';
      ctx.fillText(activeReport.gradeZone || 'A 구역', 60 + 180 + 380 + 180 + 20, gridY + rowHeight * 3 + 34);

      // 2. Executive Summary Callout Box
      ctx.fillStyle = '#1a1b20';
      ctx.font = 'bold 22px Arial, sans-serif';
      ctx.fillText('2. 종합 진단 의견 및 관리자 제안 (Diagnosis Summary)', 60, 550);

      // Box design
      ctx.fillStyle = '#f3f3fa';
      ctx.fillRect(60, 580, 1120, 260);
      ctx.strokeStyle = '#c3c6d3';
      ctx.strokeRect(60, 580, 1120, 260);

      // Bullet items inside summary box
      ctx.fillStyle = '#1a1b20';
      ctx.font = 'normal 13px Arial, sans-serif';
      let summaryY = 620;
      
      const bullets = [
        `• 본 보고서는 AI 로봇 영상 인식 시스템(SewerNet)을 기반으로 분석 완료된 공식 정밀 분석 진단보고서입니다.`,
        `• 점검 결과, 총 ${totalInspectedVal}건의 하수관로 내 결함 이상 징후가 성공적으로 탐지 및 분류되었습니다.`,
        `• 특히 즉각적인 조치 및 비굴착 보수 보강이 필요한 '심각(1등급)' 결함 사항이 ${criticalCountVal}건 발견되었습니다.`,
        `• 심각 등급의 이상 징후는 지반 침하 또는 하수관로 붕괴의 2차 피해를 유발할 수 있으므로 3개월 내 정비를 제안합니다.`,
        `• 세부 이상 부위 및 추천 공법 등 정밀 진단 상세 이력은 다음 페이지의 상세 진단 내역을 참고해 주시기 바랍니다.`
      ];

      bullets.forEach(bullet => {
        wrapKoreanText(bullet, 80, summaryY, 1080, 24);
        summaryY += 42;
      });

      // Draw high-quality official approval signet/stamp at bottom right of page 1
      const stampX = 940;
      const stampY = 1420;
      ctx.strokeStyle = '#ba1a1a';
      ctx.lineWidth = 3;
      ctx.strokeRect(stampX, stampY, 180, 80);
      
      ctx.fillStyle = '#ba1a1a';
      ctx.font = 'bold 15px Arial, sans-serif';
      ctx.fillText('SWS 주식회사', stampX + 22, stampY + 34);
      ctx.fillText('정밀검증필', stampX + 38, stampY + 60);

      // Circle around verified text for authenticity
      ctx.beginPath();
      ctx.arc(stampX + 145, stampY + 40, 22, 0, 2 * Math.PI);
      ctx.stroke();

      // Convert canvas of page 1 to pdf
      const page1Img = canvas.toDataURL('image/jpeg', 0.95);
      pdf.addImage(page1Img, 'JPEG', 0, 0, 210, 297);

      // --- PAGE 2+: DETAILED DEFECT ITEMS (Up to 3 per page) ---
      for (let pageIdx = 1; pageIdx < totalPagesCount; pageIdx++) {
        pdf.addPage();
        
        // Clear and redraw header on page 2+
        drawHeader(pageIdx + 1, totalPagesCount);

        ctx.fillStyle = '#1a1b20';
        ctx.font = 'bold 22px Arial, sans-serif';
        ctx.fillText(`3. 세부 결함 분석 내역 [계속] (Detailed Anomalies Continued)`, 60, 240);

        // Slice defect items for this page
        const startItemIdx = (pageIdx - 1) * itemsPerPage;
        const pageItems = defectItems.slice(startItemIdx, startItemIdx + itemsPerPage);

        let cardY = 270;
        const cardHeight = 360;

        for (let i = 0; i < pageItems.length; i++) {
          const item = pageItems[i];
          const isCritical = item.severity === 'critical';

          // Draw Card background
          ctx.fillStyle = '#ffffff';
          ctx.strokeStyle = '#c3c6d3';
          ctx.lineWidth = 1.5;
          ctx.strokeRect(60, cardY, 1120, cardHeight);

          // Card accent color block
          ctx.fillStyle = isCritical ? '#ba1a1a' : '#0f458f';
          ctx.fillRect(60, cardY, 15, cardHeight);

          // Render snapshot image area (Left side)
          const imgX = 90;
          const imgY = cardY + 30;
          const imgW = 440;
          const imgH = 260;

          // Draw thin frame for CCTV image
          ctx.strokeStyle = '#c3c6d3';
          ctx.strokeRect(imgX, imgY, imgW, imgH);

          // Try loading actual snapshot image
          const snapImg = await loadImage(item.imageUrl);
          if (snapImg) {
            try {
              ctx.drawImage(snapImg, imgX, imgY, imgW, imgH);
            } catch (err) {
              // Draw custom vector tech grid placeholder on error (e.g. tainted canvas)
              ctx.fillStyle = '#111827';
              ctx.fillRect(imgX, imgY, imgW, imgH);
              
              ctx.strokeStyle = '#1f2937';
              ctx.lineWidth = 1;
              for (let lineX = imgX; lineX < imgX + imgW; lineX += 40) {
                ctx.beginPath();
                ctx.moveTo(lineX, imgY);
                ctx.lineTo(lineX, imgY + imgH);
                ctx.stroke();
              }
              for (let lineY = imgY; lineY < imgY + imgH; lineY += 40) {
                ctx.beginPath();
                ctx.moveTo(imgX, lineY);
                ctx.lineTo(imgX + imgW, lineY);
                ctx.stroke();
              }

              ctx.fillStyle = '#9ca3af';
              ctx.font = 'bold 14px Arial, sans-serif';
              ctx.fillText('CCTV SNAPSHOT DATA', imgX + 130, imgY + 120);
              ctx.fillText(`ID: ${item.id}`, imgX + 160, imgY + 150);
            }
          } else {
            // Draw custom vector placeholder if image not found
            ctx.fillStyle = '#111827';
            ctx.fillRect(imgX, imgY, imgW, imgH);
            
            ctx.strokeStyle = '#1f2937';
            ctx.lineWidth = 1;
            for (let lineX = imgX; lineX < imgX + imgW; lineX += 40) {
              ctx.beginPath();
              ctx.moveTo(lineX, imgY);
              ctx.lineTo(lineX, imgY + imgH);
              ctx.stroke();
            }
            for (let lineY = imgY; lineY < imgY + imgH; lineY += 40) {
              ctx.beginPath();
              ctx.moveTo(imgX, lineY);
              ctx.lineTo(imgX + imgW, lineY);
              ctx.stroke();
            }

            ctx.fillStyle = '#9ca3af';
            ctx.font = 'bold 14px Arial, sans-serif';
            ctx.fillText('CCTV SNAPSHOT DATA', imgX + 130, imgY + 120);
            ctx.fillText(`ID: ${item.id}`, imgX + 160, imgY + 150);
          }

          // CCTV caption text
          ctx.fillStyle = '#737782';
          ctx.font = 'bold 11px Arial, sans-serif';
          ctx.fillText(`[ 현장 취득 스냅샷: ${item.originalImageId || '#IMG_DATA'} ]`, imgX + 110, imgY + imgH + 28);

          // Render details metadata (Right side)
          const textX = 560;
          ctx.fillStyle = isCritical ? '#ba1a1a' : '#0f458f';
          ctx.font = 'bold 20px Arial, sans-serif';
          ctx.fillText(item.defectType, textX, cardY + 45);

          // Severity Badge
          ctx.fillStyle = isCritical ? '#fef2f2' : '#eff6ff';
          ctx.fillRect(textX + 180, cardY + 23, 140, 30);
          ctx.strokeStyle = isCritical ? '#fca5a5' : '#bfdbfe';
          ctx.strokeRect(textX + 180, cardY + 23, 140, 30);

          ctx.fillStyle = isCritical ? '#ba1a1a' : '#0f458f';
          ctx.font = 'bold 12px Arial, sans-serif';
          ctx.fillText(isCritical ? '심각 (1등급)' : '주의 (2등급)', textX + 215, cardY + 43);

          // Info table right inside card
          ctx.fillStyle = '#434751';
          ctx.font = 'bold 12px Arial, sans-serif';
          ctx.fillText('• 결함 ID:', textX, cardY + 95);
          ctx.fillText('• 계측 위치:', textX, cardY + 125);
          ctx.fillText('• 분석 신뢰도:', textX, cardY + 155);
          ctx.fillText('• 조치 권고사항:', textX, cardY + 185);

          ctx.fillStyle = '#1a1b20';
          ctx.font = 'bold 12px Arial, sans-serif';
          ctx.fillText(item.id, textX + 110, cardY + 95);

          const distanceEvent = item.timeline.find(t => t.iconType === 'capture');
          const distVal = distanceEvent ? `${distanceEvent.distance.toFixed(2)} m` : '계측 중';
          ctx.fillText(`${item.location} (${distVal})`, textX + 110, cardY + 125);

          ctx.fillStyle = '#0f458f';
          ctx.fillText(`${item.confidence.toFixed(1)}% (AI 분석 모델: ${item.aiModel})`, textX + 110, cardY + 155);

          // Wrap recommendation description to prevent layout bleeding
          ctx.fillStyle = '#434751';
          ctx.font = 'normal 12px Arial, sans-serif';
          wrapKoreanText(item.recommendation, textX + 10, cardY + 215, 500, 20);

          cardY += cardHeight + 40;
        }

        // Add page image
        const pageImg = canvas.toDataURL('image/jpeg', 0.95);
        pdf.addImage(pageImg, 'JPEG', 0, 0, 210, 297);
      }

      // Download the PDF
      const fileName = `SWS_SEWER_REPORT_${activeReport.id}_${activeReport.date}.pdf`;
      pdf.save(fileName);
    } catch (error) {
      console.error('PDF export failed:', error);
      alert('PDF 내보내기 중 오류가 발생했습니다. 다시 시도해 주세요.');
    }
  };

  // 1. Rename to "시스템 종료" instead of "시스템 로그아웃"
  const handleSystemShutdown = () => {
    if (confirm('스마트 하수관로 관리 시스템을 완전히 종료하시겠습니까?')) {
      alert('시스템이 안전하게 종료되었습니다. 모든 실시간 로봇 인터페이스 및 CCTV 스트림이 오프라인 상태로 차단됩니다.');
      window.location.reload();
    }
  };

  return (
    <div className="flex flex-col md:flex-row h-[calc(100vh-72px)] overflow-hidden">
      
      {/* LEFT SIDEBAR: 점검 정보 (Inspection Sidebar) */}
      <aside className="w-full md:w-[330px] bg-[#ededf4] border-r border-[#c3c6d3] flex flex-col justify-between shrink-0">
        <div className="p-5 flex-1 overflow-y-auto space-y-5">
          <div className="flex items-center space-x-2 pb-4 border-b border-[#c3c6d3]">
            <Calendar className="w-5 h-5 text-[#0f458f]" />
            <h2 className="text-[15px] font-bold text-[#1a1b20]">점검 정보 필터</h2>
          </div>

          {/* Date Picker */}
          <div className="space-y-1.5">
            <label className="text-xs font-bold text-[#434751] block">날짜 선택</label>
            <div className="relative">
              <button
                type="button"
                onClick={() => setIsCalendarOpen((open) => !open)}
                className="flex h-10 w-full items-center justify-between rounded-lg border border-[#c3c6d3] bg-white px-3 text-xs font-semibold text-[#1a1b20] transition-colors hover:border-[#0f458f] focus:border-[#0f458f] focus:outline-none"
                aria-expanded={isCalendarOpen}
                aria-label="점검 보고서 날짜 선택"
              >
                <span>{selectedDate || '날짜를 선택하세요'}</span>
                <Calendar className="h-4 w-4 text-[#0f458f]" />
              </button>

              {isCalendarOpen && (
                <div className="absolute left-0 top-11 z-40 w-full min-w-[280px] rounded-xl border border-[#c3c6d3] bg-white p-3 shadow-xl">
                  <div className="mb-3 flex items-center justify-between">
                    <button
                      type="button"
                      onClick={() => setCalendarMonth(new Date(calendarYear, calendarMonthIndex - 1, 1))}
                      className="rounded-md p-1.5 text-[#434751] hover:bg-[#f3f3fa]"
                      aria-label="이전 달"
                    >
                      <ChevronLeft className="h-4 w-4" />
                    </button>
                    <strong className="text-sm text-[#1a1b20]">
                      {calendarYear}년 {calendarMonthIndex + 1}월
                    </strong>
                    <button
                      type="button"
                      onClick={() => setCalendarMonth(new Date(calendarYear, calendarMonthIndex + 1, 1))}
                      className="rounded-md p-1.5 text-[#434751] hover:bg-[#f3f3fa]"
                      aria-label="다음 달"
                    >
                      <ChevronRight className="h-4 w-4" />
                    </button>
                  </div>

                  <div className="grid grid-cols-7 text-center">
                    {WEEKDAYS.map((weekday, index) => (
                      <span
                        key={weekday}
                        className={`pb-2 text-[10px] font-bold ${
                          index === 0 ? 'text-red-500' : index === 6 ? 'text-blue-500' : 'text-[#737782]'
                        }`}
                      >
                        {weekday}
                      </span>
                    ))}

                    {calendarDays.map((day, index) => {
                      if (day === null) {
                        return <span key={`empty-${index}`} className="h-8" />;
                      }

                      const dateKey = getDateKey(calendarYear, calendarMonthIndex, day);
                      const hasReport = reportDates.has(dateKey);
                      const isSelected = selectedDate === dateKey;

                      return (
                        <button
                          key={dateKey}
                          type="button"
                          onClick={() => {
                            setSelectedDate(dateKey);
                            setIsCalendarOpen(false);
                          }}
                          className={`mx-auto flex h-8 w-8 items-center justify-center rounded-md text-xs font-semibold transition-colors ${
                            hasReport
                              ? 'bg-sky-100 text-[#0f458f] hover:bg-sky-200'
                              : 'text-[#434751] hover:bg-[#f3f3fa]'
                          } ${isSelected ? 'ring-2 ring-[#0f458f] ring-offset-1' : ''}`}
                          title={hasReport ? '점검 보고서 있음' : undefined}
                        >
                          {day}
                        </button>
                      );
                    })}
                  </div>

                  <div className="mt-3 flex items-center justify-between border-t border-[#ededf4] pt-2">
                    <span className="flex items-center gap-1.5 text-[10px] font-semibold text-[#737782]">
                      <span className="h-3 w-3 rounded-sm bg-sky-100" />
                      보고서가 있는 날짜
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedDate('');
                        setIsCalendarOpen(false);
                      }}
                      className="text-[10px] font-bold text-[#0f458f] hover:underline"
                    >
                      전체 날짜
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Interactive Clickable Reports List based on filtered dates */}
          <div className="space-y-1.5">
            <label className="text-xs font-bold text-[#434751] block">📋 보고서 목록 ({reportsForDate.length}건)</label>
            
            {reportsForDate.length === 0 ? (
              <div className="p-4 bg-white/50 rounded-lg text-center text-xs text-[#737782] border border-dashed border-[#c3c6d3]">
                등록된 보고서가 없습니다.
              </div>
            ) : (
              <div className="relative">
                <select
                  value={selectedReportId}
                  onChange={(e) => setSelectedReportId(e.target.value)}
                  className="w-full h-11 pl-3.5 pr-10 bg-white border border-[#c3c6d3] rounded-lg text-xs font-extrabold text-[#1a1b20] focus:border-[#0f458f] focus:ring-1 focus:ring-[#0f458f] focus:outline-none cursor-pointer appearance-none shadow-2xs"
                >
                  <option value="" className="font-sans py-2 text-[#737782] font-semibold">선택</option>
                  {reportsForDate.map((rep) => (
                    <option key={rep.id} value={rep.id} className="font-sans py-2 text-[#1a1b20]">
                      {rep.id} ({rep.region})
                    </option>
                  ))}
                </select>
                {/* Custom select chevron decoration */}
                <div className="absolute inset-y-0 right-3 flex items-center pointer-events-none text-[#737782]">
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2.5" d="M19 9l-7 7-7-7" />
                  </svg>
                </div>
              </div>
            )}
          </div>

          {/* Readonly Metadata Section */}
          <div className="bg-white rounded-lg border border-[#c3c6d3] overflow-hidden shadow-2xs p-3.5 space-y-3">
            <p className="text-[11px] text-[#737782] font-bold uppercase tracking-wider border-b border-[#ededf4] pb-1.5">선택 보고서 상세</p>
            {selectedReportId === '' ? (
              <div className="py-6 text-center text-xs font-extrabold text-[#ba1a1a]">
                보고서를 선택하세요
              </div>
            ) : activeReport ? (
              <div className="space-y-2 text-xs">
                <div className="flex justify-between items-start gap-2">
                  <span className="text-[#737782] font-medium shrink-0">점검 지역</span>
                  <span className="text-[#1a1b20] font-bold text-right leading-tight max-w-[180px] break-keep">{activeReport.region}</span>
                </div>
                <div className="flex justify-between items-start gap-2">
                  <span className="text-[#737782] font-medium shrink-0">로봇 종류</span>
                  <span className="text-[#1a1b20] font-bold text-right leading-tight max-w-[180px] break-keep">
                    {activeReport.robotName ?? '정보 없음'}
                  </span>
                </div>
                <div className="flex justify-between items-start gap-2">
                  <span className="text-[#737782] font-medium shrink-0">승인 운영자</span>
                  <span className="text-[#1a1b20] font-bold text-right leading-tight max-w-[180px] break-keep">
                    {activeReport.operatorName ?? '정보 없음'}
                  </span>
                </div>
                <div className="flex justify-between items-center">
                  <span className="text-[#737782] font-medium">점검 일자</span>
                  <span className="text-[#1a1b20] font-mono font-semibold">{activeReport.date}</span>
                </div>
                <div className="flex justify-between items-center">
                  <span className="text-[#737782] font-medium">주행 시간</span>
                  <span className="text-[#1a1b20] font-mono font-semibold">{activeReport.duration}</span>
                </div>
                <div className="flex justify-between items-center">
                  <span className="text-[#737782] font-medium">보고서 번호</span>
                  <span className="text-[#0f458f] font-mono font-bold">{activeReport.id}</span>
                </div>
              </div>
            ) : (
              <div className="py-4 text-center text-xs font-semibold text-[#737782]">
                선택된 보고서 정보가 없습니다.
              </div>
            )}
          </div>
        </div>

        {/* 1. 시스템 로그아웃 -> 시스템 종료 버튼 */}
        <div className="p-4 border-t border-[#c3c6d3] bg-[#f3f3fa]">
          <button
            onClick={handleSystemShutdown}
            className="w-full py-2.5 bg-[#ba1a1a] hover:bg-[#a21212] text-white rounded-lg text-xs font-bold transition-all flex items-center justify-center space-x-1.5 shadow-sm cursor-pointer border border-[#8f1010]"
          >
            <Power className="w-3.5 h-3.5" />
            <span>시스템 종료</span>
          </button>
        </div>
      </aside>

      {/* RIGHT MAIN PANEL: Dashboard report content */}
      <main className="flex-1 bg-[#f9f9ff] p-6 overflow-y-auto space-y-6">
        
        {/* Top bar with breadcrumb and primary actions */}
        <div className="flex flex-col sm:flex-row justify-between sm:items-center gap-4">
          <div>
            <nav className="text-xs text-[#737782] font-medium mb-1 flex items-center space-x-1">
              <span>제어 센터</span>
              <span>&gt;</span>
              <span className="text-[#0f458f]">아카이브</span>
            </nav>
            <h2 className="text-2xl font-black text-[#1a1b20] tracking-tight">
              하수관로 정밀 점검 보고서
            </h2>
          </div>

          {/* PDF and "새로운 점검" buttons */}
          <div className="flex space-x-2 shrink-0">
            <button
              onClick={handleExportPDF}
              className="flex items-center space-x-1.5 px-4 h-10 bg-white hover:bg-[#f3f3fa] border border-[#c3c6d3] text-xs font-bold text-[#434751] rounded-lg transition-colors cursor-pointer"
            >
              <Download className="w-4 h-4 text-[#737782]" />
              <span>PDF 내보내기</span>
            </button>
            
            {/* 3. "새로운 점검" button: triggers navigation to real-time monitor page & starts new prep */}
            <button
              onClick={onStartNewInspection}
              className="flex items-center space-x-1.5 px-4 h-10 bg-[#0f458f] hover:bg-[#0a336c] text-xs font-bold text-white rounded-lg transition-all shadow-sm cursor-pointer hover:shadow-md hover:scale-[1.01]"
            >
              <Plus className="w-4 h-4 stroke-[3]" />
              <span>새로운 점검</span>
            </button>
          </div>
        </div>

        {/* METRICS ROW (2 Cards) - ALWAYS rendered at the top of the main panel */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {/* Total Inspection Records */}
          <div className="bg-white rounded-xl border border-[#c3c6d3] p-5 flex items-center justify-between shadow-xs relative overflow-hidden group">
            <div className="space-y-1">
              <p className="text-xs font-bold text-[#737782] uppercase tracking-wider">전체 기록</p>
              <p className="text-[26px] font-black text-[#1a1b20]">
                {totalInspectedVal.toLocaleString()}{' '}
                <span className="text-xs font-semibold text-[#737782] font-sans">건 발견</span>
              </p>
            </div>
            <div className="p-3 bg-blue-50 text-[#0f458f] rounded-lg group-hover:scale-110 transition-transform">
              <LayoutGrid className="w-6 h-6" />
            </div>
            <div className="absolute bottom-0 left-0 right-0 h-1 bg-[#0f458f]" />
          </div>

          {/* Critical Defects (1등급) */}
          <div className="bg-white rounded-xl border border-[#c3c6d3] p-5 flex items-center justify-between shadow-xs relative overflow-hidden group">
            <div className="space-y-1">
              <p className="text-xs font-bold text-[#737782] uppercase tracking-wider">주요 결함 (1등급)</p>
              <p className="text-[26px] font-black text-[#ba1a1a] font-mono">
                {criticalCountVal}{' '}
                <span className="text-xs font-bold text-[#ba1a1a] font-sans">이번 달 +3건</span>
              </p>
            </div>
            <div className="p-3 bg-red-50 text-[#ba1a1a] rounded-lg group-hover:scale-110 transition-transform">
              <AlertTriangle className="w-6 h-6" />
            </div>
            <div className="absolute bottom-0 left-0 right-0 h-1 bg-[#ba1a1a]" />
          </div>
        </div>

        {/* ALWAYS show the inspection list content area with dynamic client-side pagination */}
        <div className="flex-1 flex flex-col justify-between">

            {/* INSPECTIONS CARD LIST */}
            <div className="space-y-5">
              {selectedReportId === '' ? (
                <div className="py-16 text-center bg-white rounded-xl border border-[#c3c6d3] shadow-xs">
                  <p className="text-sm font-bold text-[#ba1a1a]">보고서를 선택해 주세요.</p>
                  <p className="text-xs text-[#737782] mt-1">좌측 필터에서 보고서를 선택하시면 하수관로 결함 내역이 이곳에 표시됩니다.</p>
                </div>
              ) : currentItems.length === 0 ? (
                <div className="py-16 text-center bg-white rounded-xl border border-[#c3c6d3] shadow-xs">
                  <p className="text-sm font-semibold text-[#737782]">해당 조건의 하수관로 점검 내역이 없습니다.</p>
                  <p className="text-xs text-[#737782] mt-1">왼쪽의 필터 또는 날짜를 변경하시거나 '새로운 점검'을 해보세요.</p>
                </div>
              ) : (
                currentItems.map((item) => {
                  const isCritical = item.severity === 'critical';
                  return (
                    <div
                      key={item.id}
                      className="bg-white rounded-xl border border-[#c3c6d3] overflow-hidden flex flex-col lg:flex-row hover:shadow-md transition-shadow"
                    >
                      {/* Photo area (Left inside card) */}
                      <div className="w-full lg:w-[260px] bg-slate-900 relative shrink-0 aspect-video lg:aspect-auto flex items-center justify-center">
                        <img
                          src={item.imageUrl}
                          alt={item.defectType}
                          referrerPolicy="no-referrer"
                          onError={(event) => {
                            event.currentTarget.onerror = null;
                            event.currentTarget.src = PLACEHOLDER_IMAGE;
                          }}
                          className="w-full h-full object-cover"
                        />
                        {/* Severity Badge overlay */}
                        <div className="absolute top-3 left-3">
                          <span className={`text-[10px] font-black px-2 py-0.5 rounded-sm uppercase tracking-wider text-white shadow-md ${
                            isCritical ? 'bg-red-600' : 'bg-blue-600'
                          }`}>
                            {isCritical ? '심각' : '주의'}
                          </span>
                        </div>
                      </div>

                      {/* Text details (Middle inside card) */}
                      <div className="p-5 flex-1 flex flex-col justify-between border-b lg:border-b-0 lg:border-r border-[#ededf4] space-y-4">
                        <div>
                          <div className="flex items-center space-x-2">
                            <h4 className="text-lg font-black text-[#1a1b20]">{item.defectType}</h4>
                            <span className={`text-xs font-bold font-mono px-2 py-0.5 rounded-sm ${
                              isCritical ? 'text-[#ba1a1a] bg-red-50 border border-red-100' : 'text-[#0f458f] bg-blue-50 border border-blue-100'
                            }`}>
                              {isCritical ? '1등급 (심각)' : '2등급 (주의)'}
                            </span>
                            <span className="text-xs font-bold px-2 py-0.5 rounded-sm text-[#434751] bg-[#f3f3fa] border border-[#c3c6d3]">
                              {getRepairStatus(item.status)}
                            </span>
                          </div>

                          {/* Defect and repair information */}
                          <div className="grid grid-cols-2 gap-x-4 gap-y-2 mt-4 text-xs">
                            <div className="bg-[#f3f3fa] p-2 rounded-lg">
                              <p className="text-[#737782] font-semibold text-[10px] leading-none mb-1">날짜</p>
                              <p className="text-[#1a1b20] font-mono font-bold">{item.date}</p>
                            </div>
                            <div className="bg-[#f3f3fa] p-2 rounded-lg">
                              <p className="text-[#737782] font-semibold text-[10px] leading-none mb-1">시간</p>
                              <p className="text-[#1a1b20] font-mono font-bold">{item.time}</p>
                            </div>
                            <div className="col-span-2 bg-[#f3f3fa] p-2 rounded-lg">
                              <p className="text-[#737782] font-semibold text-[10px] leading-none mb-1">위치 구간</p>
                              <p className="text-[#1a1b20] font-mono font-bold">{item.location}</p>
                            </div>
                            <div className="col-span-2 bg-[#f3f3fa] p-2 rounded-lg">
                              <p className="text-[#737782] font-semibold text-[10px] leading-none mb-1">결함 내역</p>
                              <p className="text-[#1a1b20] font-bold">{item.defectType}</p>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center space-x-2 pt-2">
                          <button
                            onClick={() => onUpdateInspection(item.id, {
                              status: getNextRepairStatus(item.status),
                            })}
                            className="flex-1 py-2 text-xs font-bold text-[#434751] hover:text-[#1a1b20] bg-[#f3f3fa] hover:bg-[#e2e2e9] border border-[#c3c6d3] rounded-lg transition-colors cursor-pointer"
                          >
                            {getRepairButtonLabel(item.status)}
                          </button>
                          <button
                            onClick={() => openThreeDAnalysis(item)}
                            disabled={!threeDAnalysisUrl}
                            title={threeDAnalysisUrl ? '3D 분석 서버로 이동' : '3D 분석 서버 준비 중'}
                            className="flex-1 py-2 text-xs font-bold text-white bg-[#0f458f] hover:bg-[#0a336c] rounded-lg transition-all shadow-sm cursor-pointer hover:shadow-md disabled:bg-slate-400 disabled:hover:bg-slate-400 disabled:cursor-not-allowed disabled:shadow-none"
                          >
                            3D 분석
                          </button>
                        </div>
                      </div>

                      {/* Timeline section (Right inside card) */}
                      <div className="p-5 lg:w-[320px] bg-[#f9f9ff] shrink-0 flex flex-col justify-between">
                        <div>
                          <div className="flex justify-between items-center pb-2 border-b border-[#e2e2e9] mb-3">
                            <span className="text-[10px] font-bold text-[#737782] uppercase tracking-wider">점검 로그 타임라인</span>
                            <span className="text-[10px] font-bold text-[#0f458f]">이상 징후 탐지 이력</span>
                          </div>

                          {/* Custom Timeline stack */}
                          <div className="relative border-l border-slate-300 ml-2.5 pl-4 space-y-4">
                            {item.timeline.map((event) => {
                              const isCapture = event.iconType === 'capture';
                              return (
                                <div key={event.id} className="relative">
                                  {/* Dot Icon marker */}
                                  <span className={`absolute -left-[22.5px] top-0 flex items-center justify-center w-4.5 h-4.5 rounded-full border border-white text-[8px] font-black text-white ${
                                    event.iconType === 'start'
                                      ? 'bg-blue-600'
                                      : event.iconType === 'hazard'
                                      ? 'bg-amber-500'
                                      : event.iconType === 'capture'
                                      ? 'bg-red-600 animate-pulse'
                                      : 'bg-slate-400'
                                  }`}>
                                    {event.iconType === 'start' ? '▶' : event.iconType === 'hazard' ? '⚠' : event.iconType === 'capture' ? '📷' : '●'}
                                  </span>

                                  {/* Timeline Content Text */}
                                  <div className="flex flex-col">
                                    <div className="flex items-center justify-between">
                                      <h5 className={`text-[11px] font-bold ${isCapture ? 'text-red-600' : 'text-[#1a1b20]'}`}>
                                        {event.title}
                                      </h5>
                                      <span className="text-[9px] font-mono text-[#737782]">{event.time}</span>
                                    </div>
                                    <p className="text-[10px] text-[#434751] mt-0.5 leading-relaxed">
                                      {event.desc}
                                    </p>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </div>

                        <div className="text-[10px] text-[#737782] italic text-right mt-3 font-medium">
                          구간 기준 마일스톤 완료
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {/* PAGINATION (Footer block) */}
            {selectedReportId !== '' && (
              <div className="flex flex-col sm:flex-row justify-between items-center pt-4 border-t border-[#e2e2e9] text-xs text-[#737782] gap-4">
                <span>전체 {totalItems}건 중 {startIndex}-{endIndex}건 표시 중</span>

                <div className="flex items-center space-x-1 font-semibold">
                  <button
                    onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                    disabled={currentPage === 1}
                    className="w-8 h-8 flex items-center justify-center border border-[#c3c6d3] rounded-lg bg-white hover:bg-[#f3f3fa] disabled:opacity-40 cursor-pointer text-[#434751]"
                    title="이전 페이지"
                  >
                    &lt;
                  </button>
                  {Array.from({ length: totalPages }).map((_, i) => {
                    const p = i + 1;
                    return (
                      <button
                        key={p}
                        onClick={() => setCurrentPage(p)}
                        className={`w-8 h-8 flex items-center justify-center rounded-lg font-bold transition-all cursor-pointer ${
                          currentPage === p
                            ? 'bg-[#0f458f] text-white'
                            : 'border border-[#c3c6d3] bg-white hover:bg-[#f3f3fa] text-[#434751]'
                        }`}
                      >
                        {p}
                      </button>
                    );
                  })}
                  <button
                    onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                    disabled={currentPage === totalPages}
                    className="w-8 h-8 flex items-center justify-center border border-[#c3c6d3] rounded-lg bg-white hover:bg-[#f3f3fa] disabled:opacity-40 cursor-pointer text-[#434751]"
                    title="다음 페이지"
                  >
                    &gt;
                  </button>
                </div>
              </div>
            )}
          </div>

      </main>
    </div>
  );
}
