import { ChevronRight, X } from 'lucide-react';
import type {
  AdminDong,
  DongListResponse,
  PriorityHistoryResponse,
  PriorityScoreDetail,
  PriorityScoreSummary,
  PrioritySidoSummary,
} from '../../api/priority';
import { GRADE_COLORS, MISSING_BAR, sidoColor } from './geo';

export function SidoListPanel({
  rows,
  onSelect,
}: {
  rows: PrioritySidoSummary[];
  onSelect: (sidoCode: string) => void;
}) {
  const sorted = [...rows].sort((a, b) => a.rank - b.rank);
  return (
    <div>
      <div className="px-4 py-3 border-b border-[#eeeef2]">
        <h3 className="text-sm font-bold text-[#1a1b20]">시도 순위</h3>
        <p className="text-[11px] text-[#898781] mt-0.5">
          관로 연장 가중 평균 · 클릭하면 시군구 단위로 들어갑니다
        </p>
      </div>
      <ul className="max-h-[620px] overflow-y-auto divide-y divide-[#f4f4f7]">
        {sorted.map((row) => (
          <li key={row.sido_code}>
            <button
              onClick={() => onSelect(row.sido_code)}
              className="w-full flex items-center gap-3 px-4 py-2.5 text-left hover:bg-[#f6f8fd] transition-colors cursor-pointer"
            >
              <span className="w-7 text-sm font-bold text-[#0f458f] tabular-nums">
                {row.rank}
              </span>
              <span
                className="inline-block w-3 h-3 rounded-[3px] shrink-0"
                style={{ backgroundColor: sidoColor(row.rank, sorted.length) }}
              />
              <span className="flex-1 min-w-0">
                <span className="block text-sm font-medium text-[#1a1b20] truncate">
                  {row.sido_name}
                </span>
                <span className="block text-[11px] text-[#898781] tabular-nums">
                  가중 위험도 {row.weighted_score.toFixed(3)} · 최우선{' '}
                  {row.grade_counts['5'] ?? 0}/{row.district_count}곳
                </span>
              </span>
              <ChevronRight className="w-4 h-4 text-[#c3c2b7] shrink-0" />
            </button>
          </li>
        ))}
        {sorted.length === 0 && (
          <li className="px-4 py-8 text-center text-sm text-[#898781]">
            시도 집계가 없습니다.
          </li>
        )}
      </ul>
    </div>
  );
}

export function DistrictListPanel({
  title,
  rows,
  onSelect,
  onBack,
}: {
  title: string;
  rows: PriorityScoreSummary[];
  onSelect: (code: string) => void;
  onBack: () => void;
}) {
  return (
    <div>
      <div className="flex items-center justify-between px-4 py-3 border-b border-[#eeeef2]">
        <h3 className="text-sm font-bold text-[#1a1b20]">{title}</h3>
        <button
          onClick={onBack}
          className="text-xs font-medium text-[#0f458f] hover:underline cursor-pointer"
        >
          ← 전국
        </button>
      </div>
      <ul className="max-h-[620px] overflow-y-auto divide-y divide-[#f4f4f7]">
        {rows.map((row) => (
          <li key={row.sgg_code}>
            <button
              onClick={() => onSelect(row.sgg_code)}
              className="w-full flex items-center gap-3 px-4 py-2.5 text-left hover:bg-[#f6f8fd] transition-colors cursor-pointer"
            >
              <span className="w-9 text-center shrink-0">
                <span className="block text-sm font-bold text-[#0f458f] tabular-nums">
                  {row.sido_rank ?? '—'}
                </span>
                <span className="block text-[10px] text-[#898781] tabular-nums">
                  전국 {row.rank}
                </span>
              </span>
              <span className="flex-1 min-w-0">
                <span className="block text-sm font-medium text-[#1a1b20] truncate">
                  {row.full_name.split(' ').slice(1).join(' ') || row.full_name}
                </span>
                <span className="block text-[11px] text-[#898781] tabular-nums">
                  위험도 {row.score.toFixed(3)}
                </span>
              </span>
              <span
                className="shrink-0 text-[11px] font-semibold px-2 py-0.5 rounded-full text-white"
                style={{ backgroundColor: GRADE_COLORS[row.grade] }}
              >
                {row.grade_label}
              </span>
            </button>
          </li>
        ))}
        {rows.length === 0 && (
          <li className="px-4 py-8 text-center text-sm text-[#898781]">
            표시할 시군구가 없습니다.
          </li>
        )}
      </ul>
    </div>
  );
}

export function DongListPanel({
  districtName,
  info,
  onBack,
  onFocus,
}: {
  districtName: string;
  info: DongListResponse | null;
  onBack: () => void;
  onFocus: (dong: AdminDong) => void;
}) {
  const rows = info
    ? [...info.dongs].sort((a, b) => b.subsidence_count - a.subsidence_count)
    : [];
  return (
    <div>
      <div className="flex items-center justify-between px-4 py-3 border-b border-[#eeeef2]">
        <h3 className="text-sm font-bold text-[#1a1b20]">
          {districtName.split(' ').pop()} 읍면동
        </h3>
        <button
          onClick={onBack}
          className="text-xs font-medium text-[#0f458f] hover:underline cursor-pointer"
        >
          ← 시군구
        </button>
      </div>
      {/* 점수를 내지 않는 이유를 화면에 명시합니다 — 기획서 Level 2 설계. */}
      <p className="px-4 py-2.5 text-[11px] leading-relaxed text-[#737782] bg-[#f8f9fc] border-b border-[#eeeef2]">
        {info?.note ?? '읍면동은 점수화하지 않습니다.'}
      </p>
      <ul className="max-h-[560px] overflow-y-auto divide-y divide-[#f4f4f7]">
        {rows.map((dong) => (
          <li key={dong.adm_code}>
            <button
              onClick={() => onFocus(dong)}
              className="w-full flex items-center gap-3 px-4 py-2.5 text-left hover:bg-[#f6f8fd] transition-colors cursor-pointer"
            >
              <span className="flex-1 min-w-0 text-sm font-medium text-[#1a1b20] truncate">
                {dong.adm_name.split(' ').pop()}
              </span>
              {dong.subsidence_count > 0 ? (
                <span className="shrink-0 text-[11px] tabular-nums text-[#52514e]">
                  침하 {dong.subsidence_count}건
                  {dong.sewer_cause_count > 0 && (
                    <span className="text-[#d03b3b]">
                      {' '}
                      · 하수관 {dong.sewer_cause_count}
                    </span>
                  )}
                </span>
              ) : (
                <span className="shrink-0 text-[11px] text-[#c3c2b7]">이력 없음</span>
              )}
            </button>
          </li>
        ))}
        {rows.length === 0 && (
          <li className="px-4 py-8 text-center text-sm text-[#898781]">
            읍면동 정보가 없습니다.
          </li>
        )}
      </ul>
    </div>
  );
}

export function DetailPanel({
  detail,
  loading,
  onClose,
  dongTotal = 0,
  onShowDongs,
  history,
}: {
  detail: PriorityScoreDetail | null;
  loading: boolean;
  onClose: () => void;
  dongTotal?: number;
  onShowDongs?: () => void;
  history?: PriorityHistoryResponse | null;
}) {
  if (loading || !detail) {
    return (
      <div className="flex items-center justify-center h-64 text-sm text-[#737782]">
        산정 근거를 불러오는 중…
      </div>
    );
  }

  const shares = Object.entries(detail.contribution_shares).sort(
    (a, b) => b[1] - a[1],
  );
  const missing = new Set(detail.missing_features);
  const label = (key: string) => detail.display_names[key] ?? key;

  return (
    <div>
      <div className="flex items-start justify-between px-4 py-3 border-b border-[#eeeef2]">
        <h3 className="text-sm font-bold text-[#1a1b20]">{detail.full_name}</h3>
        <button
          onClick={onClose}
          className="p-1 text-[#737782] hover:text-[#1a1b20] cursor-pointer"
          aria-label="상세 닫기"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      <div className="px-4 py-3 grid grid-cols-3 gap-2 border-b border-[#eeeef2]">
        <Stat label="전국 순위" value={`${detail.rank}위`} />
        <Stat
          label="시도 내"
          value={
            detail.sido_rank != null
              ? `${detail.sido_rank}/${detail.sido_count}위`
              : '—'
          }
        />
        <Stat label="위험도" value={detail.score.toFixed(3)} />
      </div>

      {dongTotal > 0 && onShowDongs && (
        <div className="px-4 py-2.5 border-b border-[#eeeef2]">
          <button
            onClick={onShowDongs}
            className="w-full flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-semibold text-[#0f458f] bg-[#eef3fd] hover:bg-[#dfe9fb] rounded-lg transition-colors cursor-pointer"
          >
            읍면동 {dongTotal}개 보기
            <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      <div className="px-4 py-3">
        <div className="flex items-center justify-between mb-2">
          <h4 className="text-xs font-bold text-[#52514e]">
            발생확률 기여도 (지표별)
          </h4>
          <span
            className="text-[11px] font-semibold px-2 py-0.5 rounded-full text-white"
            style={{ backgroundColor: GRADE_COLORS[detail.grade] }}
          >
            {detail.grade}등급 {detail.grade_label}
          </span>
        </div>
        <ul className="space-y-2.5">
          {shares.map(([key, share]) => {
            const isMissing = missing.has(key);
            return (
              <li key={key}>
                <div className="flex items-baseline justify-between text-xs">
                  <span className="text-[#1a1b20]">
                    {label(key)}
                    {isMissing && (
                      <span className="ml-1.5 text-[10px] text-[#898781] border border-[#e1e0d9] rounded px-1 py-px">
                        결측 · 중앙값 패딩
                      </span>
                    )}
                  </span>
                  <span className="tabular-nums text-[#52514e] font-medium">
                    {(share * 100).toFixed(1)}%
                  </span>
                </div>
                <div className="mt-1 h-2 rounded-full bg-[#f0f0f4] overflow-hidden">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.min(share * 100, 100)}%`,
                      backgroundColor: isMissing ? MISSING_BAR : '#2a78d6',
                    }}
                  />
                </div>
              </li>
            );
          })}
        </ul>

        {/* 산정 이력 — 배치가 쌓이면 순위 흐름이 그려집니다. */}
        {history && history.points.length > 0 && (
          <div className="mt-3 pt-3 border-t border-[#eeeef2]">
            <h4 className="text-xs font-bold text-[#52514e] mb-1.5">
              산정 이력 {history.points.length}건
            </h4>
            {history.points.length === 1 ? (
              <p className="text-[11px] text-[#898781]">
                첫 배치입니다 — 재산정이 쌓이면 순위 변화가 여기에 그려집니다.
              </p>
            ) : (
              <HistorySparkline points={history.points} />
            )}
            {/* 실측 비교 — 기획서 Ⅶ: 산정 결과 옆에 실제 점검 결과 */}
            <p className="mt-1.5 text-[11px] text-[#52514e]">
              {history.inspections.length > 0 ? (
                <>
                  실측: 점검{' '}
                  <span className="font-semibold tabular-nums">
                    {history.inspections.length}회
                  </span>{' '}
                  · 발견 결함{' '}
                  <span className="font-semibold tabular-nums">
                    {history.inspections.reduce(
                      (sum, item) => sum + item.defect_count,
                      0,
                    )}
                    건
                  </span>
                </>
              ) : (
                <span className="text-[#898781]">
                  실측: 이 구역 점검 이력 없음 — 세션이 생기면 산정과 나란히 비교됩니다.
                </span>
              )}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

function HistorySparkline({
  points,
}: {
  points: PriorityHistoryResponse['points'];
}) {
  // 시간 오름차순, y 는 순위(1위가 위).
  const ordered = [...points].reverse();
  const width = 320;
  const height = 56;
  const pad = 8;
  const ranks = ordered.map((point) => point.rank);
  const minRank = Math.min(...ranks);
  const maxRank = Math.max(...ranks);
  const span = Math.max(maxRank - minRank, 1);
  const x = (index: number) =>
    pad + (index / Math.max(ordered.length - 1, 1)) * (width - pad * 2);
  const y = (rank: number) => pad + ((rank - minRank) / span) * (height - pad * 2);
  const path = ordered
    .map((point, index) => `${index ? 'L' : 'M'}${x(index).toFixed(1)},${y(point.rank).toFixed(1)}`)
    .join('');
  const latest = ordered[ordered.length - 1];
  const previous = ordered[ordered.length - 2];
  const delta = previous.rank - latest.rank; // 양수 = 순위 상승(더 위험해짐)

  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-14">
        <path d={path} fill="none" stroke="#2a78d6" strokeWidth={2} />
        {ordered.map((point, index) => (
          <circle
            key={point.batch_id + String(index)}
            cx={x(index)}
            cy={y(point.rank)}
            r={3}
            fill="#2a78d6"
            stroke="#fcfcfb"
            strokeWidth={1.5}
          />
        ))}
      </svg>
      <p className="text-[11px] text-[#52514e] tabular-nums">
        {previous.rank}위 → <span className="font-semibold">{latest.rank}위</span>
        {delta !== 0 && (
          <span className={delta > 0 ? 'text-[#d03b3b]' : 'text-[#006300]'}>
            {' '}
            ({delta > 0 ? '▲' : '▼'}
            {Math.abs(delta)})
          </span>
        )}
      </p>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-[#f8f9fc] rounded-lg px-2.5 py-2 text-center">
      <p className="text-[10px] text-[#898781]">{label}</p>
      <p className="text-sm font-bold text-[#1a1b20] tabular-nums mt-0.5">{value}</p>
    </div>
  );
}
