// 우선순위 지도 드릴다운 e2e — `npm test` 에는 포함되지 않습니다 (.e2e.mjs).
//
// 필요한 것: ① vite dev 서버 (localhost:3000) ② priority API 백엔드
// (로컬 8100 프록시 또는 배포). 실행:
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
check('전국 뷰 로드', true);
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
  '시도 내 상위 배지 3개',
  (await page.locator('button[title*="전국"]').count()) === 3,
  String(await page.locator('button[title*="전국"]').count()),
);

// 중구 상세 → 읍면동
await clickLngLat(126.997, 37.56);
await page.waitForSelector('text=이 구역이 위험한 이유', { timeout: 8000 });
check('시군구 상세 패널', true);
check('순위 변화 표기', (await page.textContent('body')).includes('순위 변화'));
const dongButton = page.getByRole('button', { name: /읍면동 \d+개 보기/ });
await dongButton.waitFor({ timeout: 8000 });
await dongButton.click();
await page.waitForTimeout(2000);
const dongCount = await page.evaluate(
  () => window.__priorityMap.queryRenderedFeatures({ layers: ['dongs-fill'] }).length,
);
check('읍면동 폴리곤 렌더', dongCount > 0, String(dongCount));

// 복귀
await page.getByRole('button', { name: '전국' }).click();
await page.waitForTimeout(1200);
check(
  '전국 복귀 시 동 레이어 숨김',
  (await page.evaluate(
    () => window.__priorityMap.queryRenderedFeatures({ layers: ['dongs-fill'] }).length,
  )) === 0,
);

const pageErrors = errors.filter((e) => !e.includes('127.0.0.1:8000'));
check('페이지 오류 없음', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));

await browser.close();
console.log(failures ? `실패 ${failures}건` : '전부 통과');
process.exit(failures ? 1 : 0);
