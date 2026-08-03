# PipeCheckkk Navigation V2

V2는 9방향 Depth·YOLO 융합 profile을 입력받아 steering, throttle과 좌·우 회피 점수를 예측하는 작은 PyTorch MLP입니다.

장애물 위험이 0.60 이상이면 `FOLLOW` 출력은 사용하지 않고 `AVOID_LEFT` 또는 `AVOID_RIGHT` 중 하나만 선택합니다. 장애물 통과 action은 학습 label과 runtime action space 모두에 없습니다.
초음파 6cm 이하 측정은 접촉 장애물로 간주해 전진 출력 0의 STOP plan을 생성합니다. 제어 불가 perception, 비유한 neural 출력, 신뢰도 0.60 미만 prediction도 STOP plan으로 거부합니다.

학습:

```bash
cd /home/ssafy/S15P11C102/ai
.venv/bin/python AIAgent/scripts/train_navigation_v2.py \
  --output AIAgent/models/navigation-v2/navigation_policy.pt
```

생성되는 `navigation_policy.pt`는 로컬 실행용이며 Git에 포함하지 않습니다.
