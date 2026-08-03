import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const root = new URL('../', import.meta.url)

async function source(path) {
  return readFile(new URL(path, root), 'utf8')
}

test('unimplemented features are visibly identified without a sample report label', async () => {
  const [app, header, monitor] = await Promise.all([
    source('src/App.tsx'),
    source('src/components/Header.tsx'),
    source('src/components/RealTimeMonitor.tsx'),
  ])

  // 예전에는 `useState<number>(0)` 이 있는지 봤습니다. UI 개편으로 그 선언이
  // 사라지자 깨졌는데, 정작 이 테스트의 의도(샘플 딱지 금지 + 미구현 표시)와는
  // 무관한 구현 세부였습니다. 의도를 그대로 보는 검사로 바꿉니다.
  assert.doesNotMatch(app, /\(샘플\)/)
  assert.match(header, />점검 보고서</)
  assert.doesNotMatch(header, /점검 보고서 \(샘플\)/)
  assert.match(monitor, /결함 추가 미연동/)
  assert.match(monitor, /시스템 종료 미연동/)
  assert.doesNotMatch(monitor, /보고서 생성 미연동/)
})

test('realtime dashboard is driven by the integrated agent canonical state', async () => {
  const monitor = await source('src/components/RealTimeMonitor.tsx')

  assert.match(monitor, /agentWebSocketUrl/)
  assert.match(monitor, /postMissionAction/)
  assert.match(monitor, /eventToInspectionLog/)
  assert.match(monitor, /missionUiState/)
  assert.match(monitor, /결함 탐지 제외/)
  assert.match(monitor, /resultUi\.distanceLabel/)
  assert.match(monitor, /resultUi\.batteryLabel/)
  assert.match(monitor, /agentMission\.agentReason/)
  assert.match(monitor, /setInspectionSection\(mission\.area\)/)
  assert.match(monitor, /readAgentLogs/)
  assert.match(monitor, /readDrive/)
  assert.match(monitor, /payload\.type === 'drive\.command'/)
  assert.match(monitor, /현재 인식 모델/)
  assert.match(monitor, /현재 주행 명령/)
  assert.match(monitor, /const missionActive =/)
  assert.match(monitor, /status === '막힘 종료'/)
  assert.match(monitor, /새로운 탐사 시작/)
  assert.match(monitor, /현재 좌·우 명령값/)
  assert.match(monitor, /AI 판단 로그/)
  assert.match(monitor, /초음파 상태/)
  assert.match(monitor, /장애물 인식 상태/)
  assert.match(monitor, /AI 회피 판단/)
  assert.match(monitor, /payload\.type === 'perception\.result'/)
  assert.match(monitor, /payload\.type === 'planner\.decision'/)
  assert.doesNotMatch(monitor, /좌·우 출력 제한값/)
  assert.match(monitor, /const \[defects, setDefects\] = useState<InspectionItem\[\]>\(\[\]\)/)
})

test('dashboard exposes a Qwen-only progress announcement channel separate from AI logs', async () => {
  const monitor = await source('src/components/RealTimeMonitor.tsx')

  assert.match(monitor, /readProgressSummary/)
  assert.match(monitor, /progressAnnouncementUiState/)
  assert.match(monitor, /payload\.type === 'progress\.summary'/)
  assert.match(monitor, /Qwen2\.5-VL/)
  assert.doesNotMatch(monitor, /\['SUMMARY', 'PROGRESS', 'MISSION'\]\.includes\(category\)/)
  assert.doesNotMatch(monitor, /setProgressSummary\(mission\.message\.trim\(\)\)/)
  assert.match(monitor, /AI 판단 로그/)
})


test('dashboard exposes a server-backed V1/V2 navigation selector', async () => {
  const monitor = await source('src/components/RealTimeMonitor.tsx')

  assert.match(monitor, /readNavigation/)
  assert.match(monitor, /setNavigationVersion/)
  assert.match(monitor, /handleNavigationVersionChange/)
  assert.match(monitor, /주행 버전 선택/)
  assert.match(monitor, /V1 규칙 기반/)
  assert.match(monitor, /V2 AI 판단/)
  assert.match(monitor, /const navigationSelectable = agentMission\.state === 'IDLE'/)
  assert.match(monitor, /disabled=\{!navigationSelectable \|\| navigationChanging/)
  assert.match(monitor, /장애물 통과 없음/)
})

test('terminal mission exposes report generation and a new exploration action', async () => {
  const monitor = await source('src/components/RealTimeMonitor.tsx')

  assert.match(
    monitor,
    /\{missionTerminal && \([\s\S]*?onClick=\{handleResetMission\}[\s\S]*?새로운 탐사 시작[\s\S]*?\)\}/,
  )
  assert.match(monitor, /onClick=\{handleCreateReportAndReset\}/)
  assert.match(monitor, />\s*보고서 생성\s*</)
  assert.doesNotMatch(monitor, /보고서 생성 미연동/)
})

test('main feed uses the YOLO annotated stream without conflating Pi camera health', async () => {
  const monitor = await source('src/components/RealTimeMonitor.tsx')

  assert.match(monitor, /const YOLO_STREAM_URL = yoloStreamUrl\(import\.meta\.env\)/)
  assert.match(monitor, /src=\{YOLO_STREAM_URL\}/)
  assert.match(monitor, /alt="YOLO 장애물 탐지 영상"/)
  assert.match(monitor, /className="w-full h-full object-contain select-none"/)
  assert.doesNotMatch(monitor, /5cm 이하는 Pi 로컬 하드 STOP/)
  assert.match(monitor, />\s*YOLO 장애물 탐지 영상\s*</)
  assert.match(monitor, /원본 카메라 \(Pi\)/)
  assert.match(monitor, /cameraConnected \? 'bg-emerald-500' : 'bg-red-500'/)
  assert.match(monitor, /YOLO 주석 스트림/)
  assert.match(monitor, /readCameraHealth\(fetch, import\.meta\.env\)/)
  assert.match(monitor, /readYoloStatus\(fetch, import\.meta\.env\)/)
  assert.match(monitor, /const \[yoloStreamConnected, setYoloStreamConnected\]/)
  assert.doesNotMatch(monitor, /onLoad=\{\(\) => setCameraConnected\(true\)\}/)
  assert.match(monitor, /YOLO 모델/)
  assert.match(monitor, /YOLO 검출/)
  assert.match(monitor, /YOLO 추론 지연/)
  assert.match(monitor, /YOLO 오류/)
})

test('dashboard does not require Google Fonts at runtime', async () => {
  const html = await source('index.html')
  assert.doesNotMatch(html, /fonts\.googleapis\.com/)
  assert.doesNotMatch(html, /fonts\.gstatic\.com/)
})
