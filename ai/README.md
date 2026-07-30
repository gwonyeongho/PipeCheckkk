# AI

탐사 로봇 프로젝트의 AI 모듈 모음입니다. 결함 탐지 → 3D 재구성 → 보고서 생성으로 이어지는 파이프라인을 구성합니다.

| 모듈 | 사용 모델/기법 | 입력 | 출력 | 상태 |
|---|---|---|---|---|
| [yolo_detection](./yolo_detection/) | YOLO11n / YOLO11n-seg (+ SAM 2.1 pseudo-labeling) | 관로 내부 CCTV 이미지 | 결함(균열) bbox·세그멘테이션 마스크, 학습 가중치 | ✅ 학습 완료 |
| [3d_gsplat](./3d_gsplat/) | 3D Gaussian Splatting (gsplat) | 다시점 촬영 이미지 (COLMAP) | 3D splat(PLY), 렌더링 이미지·플라이스루 영상 | ✅ 학습 검증 완료 |
| [llm_report](./llm_report/) | LLM 요약 + PDF 렌더링 | 탐사 세션 결함 데이터 | PDF 탐사 보고서 | 🚧 설계 단계 |

## 1. yolo_detection — 결함 탐지

하수관로 내부 이미지 2,000장(COCO 포맷, 클래스: `EX`, `CL` 종방향 균열)으로 **YOLO11n**을 파인튜닝했습니다. 세그멘테이션은 **SAM 2.1**로 bbox에서 pseudo-label을 생성해 **YOLO11n-seg**를 학습했습니다.

- Detection 성능: mAP50 **0.321**, mAP50-95 0.182, Precision 0.826 / Recall 0.313
- Segmentation(Mask) 성능: mAP50 **0.261**, mAP50-95 0.122
- Precision은 높고 Recall이 낮은 상태 — 클래스 불균형(CL 2,827 vs EX 41)이 주 원인
- 산출물: `models/detect|segment/*_best.pt` 배포 가중치, `runs/`의 지표·시각화

## 2. 3d_gsplat — 탐사 현장 3D 재구성

[nerfstudio gsplat](https://github.com/nerfstudio-project/gsplat) 기반 **3D Gaussian Splatting**으로 다시점 이미지에서 현장을 3D 재구성합니다.

- 입력: COLMAP 워크스페이스(이미지 + 카메라 포즈)
- 출력: splat PLY(웹 뷰어 연동용), 렌더링 이미지, 카메라 궤적 영상(mp4)
- 검증 결과(garden 씬, 30k steps): PSNR **24.16** / SSIM 0.906 / LPIPS 0.326, 86만 가우시안, ~0.006 s/frame 실시간 렌더링
- 3DGS 기법 리서치 노트: [3d_gsplat/RESEARCH.md](./3d_gsplat/RESEARCH.md)

## 3. llm_report — 탐사 보고서 자동 생성 (예정)

탐사 완료 후 세션의 결함 데이터(유형·심각도·이미지)를 LLM으로 요약해 **PDF 형식의 점검 보고서**를 생성하는 모듈입니다. 현재 백엔드의 단순 문자열 요약을 서술형 상태 평가·조치 권고로 고도화하는 것이 목표입니다. 상세 설계는 [llm_report/README.md](./llm_report/README.md) 참고.

## 전체 파이프라인

```
로봇 탐사 (이미지 수집)
   ├──▶ yolo_detection : 결함 탐지 → 결함 이미지·메타데이터 업로드 (Cloud API)
   ├──▶ 3d_gsplat      : 다시점 이미지 → 3D 재구성 (웹 뷰어 시각화)
   └──▶ llm_report     : 탐사 종료 후 결함 데이터 요약 → PDF 보고서
```
