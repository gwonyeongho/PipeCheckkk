// 우선순위 지도 드릴다운 e2e — `npm test` 에는 포함되지 않습니다 (.e2e.mjs).
//
// 필요한 것: ① vite dev 서버 (localhost:3000) ② priority API 백엔드
// (로컬 8001 프록시). 실행:
//
//   node tests/priority-map.e2e.mjs
//
// 지도 컴포넌트가 DEV 모드에서 노출하는 window.__priorityMap 으로
// 경위도→픽셀을 변환해 실제 클릭 시나리오를 돌립니다:
// 전국(시도) → 서울 드릴다운 → 시군구 상세 → 읍면동 뷰 → 복귀.
import { chromium } from 'playwright';

const BASE = process.env.E2E_BASE_URL ?? 'http://localhost:3000';

const browser = await chromium.launch({
  args: ['--use-gl=swiftshader', '--disable-gpu-sandbox'],
});
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });

let failures = 0;
const check = (label, ok, detail = '') => {
  console.log(`  [${ok ? 'OK  ' : 'FAIL'}] ${label}${ok ? '' : `  ${detail}`}`);
  if (!ok) failures += 1;
};

const errors = [];
page.on('pageerror', (err) => errors.push(String(err)));

await page.goto(BASE, { waitUntil: 'domcontentloaded' });
// 셸에 따라 메뉴 이름이 다릅니다 (탭 헤더는 "우선순위 지도", 사이드바는 "우선순위").
await page.getByRole('button', { name: /우선순위/ }).first().click();
await page.waitForFunction(() => {
  const map = window.__priorityMap;
  return map && map.isStyleLoaded() && map.getSource('districts');
}, { timeout: 20000 });
await page.waitForTimeout(2500);
check(
  '전국 뷰 로드 (폴리곤 렌더)',
  await page.evaluate(
    () => window.__priorityMap.queryRenderedFeatures({ layers: ['districts-fill'] }).length > 0,
  ),
);
check(
  '시도 라벨 렌더 (자체 라벨 — 배경 타일에는 지명이 없음)',
  await page.evaluate(
    () => window.__priorityMap.queryRenderedFeatures({ layers: ['sido-labels'] }).length > 0,
  ),
);
check(
  '이동 제한(maxBounds) 설정됨',
  await page.evaluate(() => window.__priorityMap.getMaxBounds() !== null),
);

async function clickLngLat(lng, lat) {
  const point = await page.evaluate(
    ([x, y]) => {
      const p = window.__priorityMap.project([x, y]);
      const rect = window.__priorityMap.getContainer().getBoundingClientRect();
      return { x: rect.left + p.x, y: rect.top + p.y };
    },
    [lng, lat],
  );
  await page.mouse.click(point.x, point.y);
}

// 서울 드릴다운
await clickLngLat(126.98, 37.55);
await page.waitForTimeout(1400);
check('서울 드릴다운', (await page.textContent('body')).includes('서울특별시 시군구 순위'));
check(
  '시군구 라벨 렌더 (드릴다운한 시도만)',
  await page.evaluate(
    () => window.__priorityMap.queryRenderedFeatures({ layers: ['sgg-labels'] }).length > 0,
  ),
);

// 중구 상세 → 읍면동
await clickLngLat(126.997, 37.56);
await page.waitForSelector('text=이 구역이 위험한 이유', { timeout: 8000 });
check('시군구 상세 패널', true);
check('순위 변화 표기', (await page.textContent('body')).includes('순위 변화'));
// 강수 트리거는 참고값입니다 — 표시되더라도 "순위 미반영"이 함께 있어야
// 위 순위 표기와 헷갈리지 않습니다.
const detailText = await page.textContent('body');
check(
  '강수 반영 점수는 참고값임을 함께 표기',
  !detailText.includes('비까지 보면') || detailText.includes('순위 미반영'),
);
const dongButton = page.getByRole('button', { name: /읍면동 \d+개 보기/ });
await dongButton.waitFor({ timeout: 8000 });
await dongButton.click();
await page.waitForTimeout(2000);
const dongCount = await page.evaluate(
  () => window.__priorityMap.queryRenderedFeatures({ layers: ['dongs-fill'] }).length,
);
check('읍면동 폴리곤 렌더', dongCount > 0, String(dongCount));

// 동 클릭 = 선택 하이라이트 토글
await clickLngLat(126.997, 37.56);
await page.waitForTimeout(700);
check(
  '동 클릭 선택 하이라이트',
  await page.evaluate(
    () =>
      window.__priorityMap.queryRenderedFeatures({ layers: ['dong-selected-fill'] })
        .length > 0,
  ),
);
await clickLngLat(126.997, 37.56);
await page.waitForTimeout(700);
check(
  '같은 동 재클릭 시 선택 해제',
  (await page.evaluate(
    () =>
      window.__priorityMap.queryRenderedFeatures({ layers: ['dong-selected-fill'] })
        .length,
  )) === 0,
);

// 동 목록 클릭 = 선택 + 그 동 경계로 줌 (좌표는 클라이언트의 동 GeoJSON에서)
const zoomBeforeFocus = await page.evaluate(() => window.__priorityMap.getZoom());
await page
  .getByRole('button', { name: /확인된 이력 없음|침하 \d+건/ })
  .first()
  .click();
await page.waitForTimeout(900);
check(
  '동 목록 클릭 시 그 동으로 줌',
  (await page.evaluate(() => window.__priorityMap.getZoom())) > zoomBeforeFocus + 0.2,
);
check(
  '동 목록 클릭 시 선택 하이라이트',
  await page.evaluate(
    () =>
      window.__priorityMap.queryRenderedFeatures({ layers: ['dong-selected-fill'] })
        .length > 0,
  ),
);

// 복귀
await page.getByRole('button', { name: '전국' }).click();
await page.waitForTimeout(1200);
check(
  '전국 복귀 시 동 레이어 숨김',
  (await page.evaluate(
    () => window.__priorityMap.queryRenderedFeatures({ layers: ['dongs-fill'] }).length,
  )) === 0,
);

// ── 우측 패널만으로 드릴다운 (지도 클릭 없이 동등한 경로가 있어야 함) ──
await page.getByRole('button', { name: /부산광역시/ }).click();
await page.waitForTimeout(1500);
check(
  '패널 드릴다운: 시군구 목록',
  (await page.textContent('body')).includes('부산광역시 시군구 순위'),
);
await page.getByRole('button', { name: /해운대구/ }).click();
await page.waitForSelector('text=이 구역이 위험한 이유', { timeout: 8000 });
check('패널 드릴다운: 상세 패널', true);
await page.getByRole('button', { name: '상세 닫기' }).click();
await page.getByRole('button', { name: '전국 목록으로 돌아가기' }).click();
await page.waitForTimeout(1000);

// ── 시군구 연타: 이전 선택의 상세가 새 선택 이름 아래 남으면 안 됨 ──
await clickLngLat(126.98, 37.55); // 서울 드릴다운
await page.waitForTimeout(1400);
await clickLngLat(126.997, 37.56); // 중구
await page.waitForSelector('text=이 구역이 위험한 이유', { timeout: 8000 });
await clickLngLat(126.98, 37.585); // 종로구 — 응답을 기다리지 않고 즉시
const rightAfter = await page.textContent('body');
check(
  '연타 직후 이전 구역(중구) 상세가 남지 않음',
  !(rightAfter.includes('이 구역이 위험한 이유') && rightAfter.includes('중구')),
);
await page.waitForSelector('h3:has-text("종로구")', { timeout: 8000 });
check('연타 정착 후 마지막 선택(종로구) 표시', true);

// ── 동 뷰에서 시군구 복귀 버튼 (전국 직행과 다른 경로) ──
const dongButton2 = page.getByRole('button', { name: /읍면동 \d+개 보기/ });
await dongButton2.waitFor({ timeout: 8000 });
await dongButton2.click();
await page.waitForTimeout(1800);
await page.getByRole('button', { name: '시군구 목록으로 돌아가기' }).click();
await page.waitForTimeout(1000);
check(
  '동 뷰 → 시군구 복귀 시 동 레이어 숨김',
  (await page.evaluate(
    () => window.__priorityMap.queryRenderedFeatures({ layers: ['dongs-fill'] }).length,
  )) === 0,
);
check(
  '복귀 후 상세 패널 유지',
  (await page.textContent('body')).includes('이 구역이 위험한 이유'),
);

// ── 재산정 플로우: 버튼 → 폴링 → 완료 메시지 ──
// 입력 데이터가 그대로이므로 "변경 없음"이 와야 합니다. 예전 버그는 이 경우에도
// 옛 배치 대비 변동 수를 띄워 "누를 때마다 순위가 바뀐다"로 읽혔습니다.
await page.getByRole('button', { name: '재산정' }).click();
await page.waitForFunction(
  () => {
    const el = document.querySelector('[role="status"]');
    return el && /변경 없음|순위 변동|적재 완료|실패|초과/.test(el.textContent || '');
  },
  { timeout: 45000 },
);
const recalcText = (await page.textContent('[role="status"]')) ?? '';
check('재산정 완료', /변경 없음|순위 변동|적재 완료/.test(recalcText), recalcText);
check('입력이 같으면 "변경 없음" 표시', recalcText.includes('변경 없음'), recalcText);

// ── 탭 이탈 → 재진입 (과거 "영영 불러오는 중" 버그의 경로) ──
const otherTab = page
  .getByRole('button', { name: /실시간|모니터링|보고서|대시보드/ })
  .first();
if ((await otherTab.count()) > 0) {
  await otherTab.click();
  await page.waitForTimeout(800);
  await page.getByRole('button', { name: /우선순위/ }).first().click();
  await page.waitForFunction(
    () => {
      const map = window.__priorityMap;
      return map && map.isStyleLoaded() && map.getSource('districts');
    },
    { timeout: 20000 },
  );
  await page.waitForTimeout(1500);
  check(
    '탭 재진입 후 지도 재로드 ("불러오는 중"에 멈추지 않음)',
    await page.evaluate(
      () =>
        window.__priorityMap.queryRenderedFeatures({ layers: ['districts-fill'] }).length > 0,
    ),
  );
} else {
  console.log('  [SKIP] 다른 탭을 찾지 못해 재진입 검사를 건너뜁니다');
}

const pageErrors = errors.filter((e) => !e.includes('127.0.0.1:8000'));
check('페이지 오류 없음', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));

await browser.close();
console.log(failures ? `실패 ${failures}건` : '전부 통과');
process.exit(failures ? 1 : 0);
