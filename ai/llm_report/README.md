# LLM Report — 탐사 보고서 자동 생성 모듈

탐사(주행) 완료 후 수집된 결함 데이터를 LLM으로 요약하여 **PDF 형식의 점검 보고서**를 자동 생성하는 모듈입니다.

## 개요

로봇이 교량/시설물 탐사를 마치면, 탐사 세션 동안 YOLO 결함 탐지(`ai/yolo_detection`)가 기록한 결함 목록(균열, 백태, 박리, 철근 노출, 강재 부식)과 세션 메타데이터(탐사 구역, 로봇, 운영자, 일시)를 입력으로 받아 LLM이 보고서 본문을 작성하고, 이를 PDF 파일로 렌더링합니다.

현재 백엔드(`backend/cloud_api/app/domain/reports/`)의 보고서 생성은 결함명을 단순 문자열로 이어 붙이는 수준입니다. 이 모듈은 그 `summary`를 LLM 기반 서술형 요약으로 대체하고, 웹 화면 렌더링(`InspectionReport.tsx`)과 별개로 다운로드 가능한 PDF 산출물을 추가하는 것이 목표입니다.

## 파이프라인 (설계)

```
탐사 세션 종료
   │
   ▼
결함 데이터 수집 ──── MongoDB (sessions, defects, robots, operators)
   │                  결함 이미지 (media server)
   ▼
LLM 요약 생성 ─────── 결함 통계·심각도·위치 기반 서술형 요약
   │                  (전체 상태 평가, 주요 결함, 조치 권고사항)
   ▼
PDF 렌더링 ────────── 보고서 템플릿 + 결함 이미지 첨부
   │
   ▼
inspection_report_{session_id}.pdf
```

## 보고서 구성 (예정)

| 섹션 | 내용 |
|---|---|
| 탐사 개요 | 탐사 구역, 일시, 소요 시간, 로봇/운영자 정보 |
| 결함 통계 | 유형별 결함 수, 심각도(critical/warning) 분포 |
| LLM 종합 요약 | 결함 데이터 기반 시설물 상태 평가 및 서술형 분석 |
| 결함 상세 | 결함별 이미지, 위치, 유형, 심각도 |
| 조치 권고 | LLM이 생성한 우선순위별 보수·재점검 권고사항 |

## 입력 / 출력

- **입력**: 세션 ID → 백엔드 API(`GET /api/sessions/{session_id}` + defects)에서 결함 목록·이미지 URL 조회
- **출력**: PDF 보고서 파일 (+ 기존 `POST /api/sessions/{session_id}/reports` 응답의 `summary` 필드 고도화)

## 상태

> ⚠️ 아직 구현 전인 모듈입니다. 위 내용은 설계 방향이며, LLM 공급자(API) 및 PDF 렌더링 라이브러리(reportlab / weasyprint 등) 선정 후 구현 예정입니다.
