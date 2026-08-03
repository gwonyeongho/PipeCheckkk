import type { Feature, FeatureCollection, Geometry } from 'geojson';
import type { MunicipalityGeojson, PriorityScoreSummary } from '../../api/priority';

// 등급 1→5 순차 램프 (단일 색상, 밝음→어두움). 등급은 크기이므로 색상환을
// 돌리지 않고 한 색의 명도만 씁니다. 5(최우선)가 가장 어둡습니다.
export const GRADE_COLORS: Record<number, string> = {
  1: '#86b6ef',
  2: '#5598e7',
  3: '#2a78d6',
  4: '#1c5cab',
  5: '#0d366b',
};
export const MISSING_BAR = '#898781';
export const INACTIVE_FILL = '#d8d8d4';

// 배경지도: Carto light 래스터 타일 (OSM 기반, 무채색이라 등급색이 살아남).
export const BASEMAP_TILES = ['a', 'b', 'c'].map(
  (subdomain) =>
    `https://${subdomain}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png`,
);
export const ATTRIBUTION = '© OpenStreetMap contributors © CARTO';

// 한반도 밖으로 나갈 이유가 없습니다. 이동·줌을 데이터 bbox 주변으로 제한하되,
// 여백을 너무 조이면 전국 화면 자체가 잘려서 fitBounds 가 클램프됩니다.
export const MAX_BOUNDS_MARGIN_LON = 1.2;
export const MAX_BOUNDS_MARGIN_LAT = 0.8;
export const MIN_ZOOM = 4.8;

// 읍면동(점수 미산정) 채움색 — 등급 램프와 확실히 다른 중립 청회색.
export const DONG_FILL = '#5b7ca8';

export const EMPTY_FC: FeatureCollection = {
  type: 'FeatureCollection',
  features: [],
};

// 시도 17개를 순위 기준 5단계로 접습니다. 1위(위험 최고)가 가장 어두운 색.
export function sidoColor(rank: number, total: number): string {
  const bucket = Math.min(5, Math.max(1, Math.ceil((rank / total) * 5)));
  return GRADE_COLORS[6 - bucket];
}

export type LngLatBounds = [[number, number], [number, number]];

export interface EnrichedData {
  geojson: FeatureCollection;
  sidoBoundary: FeatureCollection;
  koreaBounds: LngLatBounds;
  sidoBounds: Map<string, LngLatBounds>;
  districtBounds: Map<string, LngLatBounds>;
}

// GeoJSON 에 색·시도코드를 심고, 시도 경계선과 시도별 bbox 를 뽑습니다.
// 시도 경계선: 두 다른 시도가 같은 변(edge)을 공유하면 그 변이 시도 경계입니다.
// 원본이 위상적으로 일관된 행정경계라 좌표가 정확히 일치합니다 (2,236변 확인).
export function enrich(
  geo: MunicipalityGeojson,
  scores: Map<string, PriorityScoreSummary>,
  sidoRank: Map<string, number>,
  sidoTotal: number,
): EnrichedData {
  let minLon = Infinity;
  let maxLon = -Infinity;
  let minLat = Infinity;
  let maxLat = -Infinity;
  const sidoBox = new Map<string, [number, number, number, number]>();
  const districtBox = new Map<string, [number, number, number, number]>();
  const edgeOwners = new Map<string, { sidos: Set<string>; a: number[]; b: number[] }>();

  const features: Feature[] = geo.features.map((feature, index) => {
    const code = feature.properties.code;
    const sido = code.slice(0, 2);
    const score = scores.get(code);
    const rank = sidoRank.get(sido);

    const rings: number[][][] =
      feature.geometry.type === 'Polygon'
        ? (feature.geometry.coordinates as number[][][])
        : (feature.geometry.coordinates as number[][][][]).flat();

    let box = sidoBox.get(sido);
    let own: [number, number, number, number] | undefined;
    for (const ring of rings) {
      for (let i = 0; i < ring.length; i += 1) {
        const [lon, lat] = ring[i];
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
        if (!box) box = [lon, lat, lon, lat];
        else {
          if (lon < box[0]) box[0] = lon;
          if (lat < box[1]) box[1] = lat;
          if (lon > box[2]) box[2] = lon;
          if (lat > box[3]) box[3] = lat;
        }
        if (!own) own = [lon, lat, lon, lat];
        else {
          if (lon < own[0]) own[0] = lon;
          if (lat < own[1]) own[1] = lat;
          if (lon > own[2]) own[2] = lon;
          if (lat > own[3]) own[3] = lat;
        }
        if (i + 1 < ring.length) {
          const a = ring[i];
          const b = ring[i + 1];
          const ka = `${a[0].toFixed(6)},${a[1].toFixed(6)}`;
          const kb = `${b[0].toFixed(6)},${b[1].toFixed(6)}`;
          const key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
          const entry = edgeOwners.get(key);
          if (entry) entry.sidos.add(sido);
          else edgeOwners.set(key, { sidos: new Set([sido]), a, b });
        }
      }
    }
    if (box) sidoBox.set(sido, box);
    if (own) districtBox.set(code, own);

    return {
      type: 'Feature',
      id: index,
      geometry: feature.geometry as Geometry,
      properties: {
        code,
        sidoCode: sido,
        name: feature.properties.name,
        sidoName: feature.properties.sido_name,
        gradeColor: score ? GRADE_COLORS[score.grade] : INACTIVE_FILL,
        sidoColor: rank != null ? sidoColor(rank, sidoTotal) : INACTIVE_FILL,
      },
    };
  });

  const boundarySegments: number[][][] = [];
  edgeOwners.forEach((entry) => {
    if (entry.sidos.size >= 2) boundarySegments.push([entry.a, entry.b]);
  });

  const sidoBounds = new Map<string, LngLatBounds>();
  sidoBox.forEach((box, sido) =>
    sidoBounds.set(sido, [
      [box[0], box[1]],
      [box[2], box[3]],
    ]),
  );
  const districtBounds = new Map<string, LngLatBounds>();
  districtBox.forEach((box, code) =>
    districtBounds.set(code, [
      [box[0], box[1]],
      [box[2], box[3]],
    ]),
  );

  return {
    geojson: { type: 'FeatureCollection', features },
    sidoBoundary: {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          properties: {},
          geometry: { type: 'MultiLineString', coordinates: boundarySegments },
        },
      ],
    },
    koreaBounds: [
      [minLon, minLat],
      [maxLon, maxLat],
    ],
    sidoBounds,
    districtBounds,
  };
}
