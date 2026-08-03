#!/usr/bin/env bash
#
# 호스트에서 실행하는 배포 스크립트.
#
# Jenkins 컨테이너 안에서는 이 일을 할 수 없다. 워크스페이스가 도커 볼륨 안에
# 있어 호스트에 존재하지 않는데, compose 의 상대 경로 바인드 마운트는 호스트
# 데몬이 해석하므로 엉뚱한 빈 디렉터리가 붙는다. gitignore 된 .env 도 워크스페이스
# 에는 없다. 그래서 배포는 호스트 체크아웃에서 돌리고, Jenkins 는 검증과 드리프트
# 감시만 맡는다 (Jenkinsfile 참고).
#
#   사용법:  scripts/deploy.sh [서비스...]      기본값: cloud-api web
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$REPO_ROOT/docker/docker-compose.cloud.yml"
cd "$REPO_ROOT"

SERVICES=("$@")
if [ ${#SERVICES[@]} -eq 0 ]; then
  SERVICES=(cloud-api web)
fi

log() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { printf '\033[31m실패: %s\033[0m\n' "$*" >&2; exit 1; }

[ -f "$REPO_ROOT/docker/.env" ] || fail "docker/.env 가 없습니다. docker/.env.example 을 복사해 채우세요."
[ -f "$REPO_ROOT/backend/cloud_api/.env" ] || fail "backend/cloud_api/.env 가 없습니다."

GIT_COMMIT="$(git rev-parse --short HEAD)"
export GIT_COMMIT
log "배포 대상 커밋 $GIT_COMMIT — 서비스: ${SERVICES[*]}"

if ! git diff --quiet || ! git diff --cached --quiet; then
  printf '\033[33m경고: 커밋되지 않은 변경이 있습니다. 배포본과 %s 가 일치하지 않게 됩니다.\033[0m\n' "$GIT_COMMIT"
fi

# compose 가 붙이는 이미지 이름은 "<프로젝트명>-<서비스명>" 이다 (프로젝트명은
# compose 파일 최상단의 name: sewer-cloud).
image_of() { echo "sewer-cloud-$1"; }

# 롤백 지점. 반드시 **이름 태그**로 잡아야 한다. `docker image inspect -f {{.Id}}`
# 가 주는 값은 containerd 이미지 저장소에서 매니페스트 리스트 다이제스트라서
# `docker tag` 가 "No such image" 로 거부한다 (2026-08-03 배포에서 실제로 롤백이
# 이 이유로 실패했다). 이름으로 태그해 두면 새 빌드가 latest 를 덮어써도 이전
# 이미지가 참조를 유지해 정리되지 않는다.
ROLLBACK_TAG="rollback-$GIT_COMMIT"
declare -a ROLLABLE=()
for service in "${SERVICES[@]}"; do
  image="$(image_of "$service")"
  if docker tag "$image:latest" "$image:$ROLLBACK_TAG" 2>/dev/null; then
    ROLLABLE+=("$image")
    echo "  롤백 지점 $image:$ROLLBACK_TAG"
  else
    echo "  $image:latest 없음 — 이 서비스는 롤백 지점 없이 진행"
  fi
done

rollback() {
  log "롤백"
  if [ ${#ROLLABLE[@]} -eq 0 ]; then
    fail "롤백 지점이 없습니다. 수동 조치가 필요합니다."
  fi
  for image in "${ROLLABLE[@]}"; do
    docker tag "$image:$ROLLBACK_TAG" "$image:latest"
    echo "  $image:latest → $ROLLBACK_TAG 로 되돌림"
  done
  docker compose -f "$COMPOSE_FILE" up -d --no-build "${SERVICES[@]}" || true
  fail "배포를 되돌렸습니다. 위 오류를 확인하세요."
}

log "빌드"
docker compose -f "$COMPOSE_FILE" build "${SERVICES[@]}"

log "기동"
docker compose -f "$COMPOSE_FILE" up -d "${SERVICES[@]}"

log "스모크 테스트"

# 컨테이너가 받을 준비가 될 때까지 기다린다. 여기서 조급하게 판정하면
# 멀쩡한 배포를 롤백한다.
wait_for() {
  local url="$1" name="$2"
  for _ in $(seq 1 30); do
    curl -sf -o /dev/null --max-time 3 "$url" && { echo "  $name 응답 OK"; return 0; }
    sleep 2
  done
  echo "  $name 이 60초 안에 응답하지 않았습니다" >&2
  return 1
}

json_field() { python3 -c "import json,sys; print(json.load(sys.stdin).get('$1',''))"; }

check_commit() {
  local url="$1" field="$2" name="$3" actual
  actual="$(curl -sf --max-time 5 "$url" | json_field "$field" 2>/dev/null || true)"
  if [ "$actual" != "$GIT_COMMIT" ]; then
    echo "  $name 커밋 불일치: 기대 $GIT_COMMIT, 실제 '${actual:-없음}'" >&2
    return 1
  fi
  echo "  $name 커밋 $actual 확인"
}

verify() {
  for service in "${SERVICES[@]}"; do
    case "$service" in
      cloud-api)
        wait_for http://127.0.0.1:8001/api/health "API" || return 1
        check_commit http://127.0.0.1:8001/api/health commit "API" || return 1
        # 우선순위 GeoJSON 은 마운트된 엔진 산출물을 읽는다. 마운트가 빠지면
        # 여기서 404 가 나므로 배포 사고를 바로 잡아낸다.
        curl -sf -o /dev/null --max-time 10 http://127.0.0.1:8001/api/priority/districts/geojson \
          || { echo "  districts/geojson 실패 — PRIORITY_DATA_DIR 마운트를 확인하세요" >&2; return 1; }
        echo "  districts/geojson OK"
        ;;
      web)
        wait_for http://127.0.0.1:8002/build-info.json "프론트" || return 1
        check_commit http://127.0.0.1:8002/build-info.json commit "프론트" || return 1
        ;;
    esac
  done

  # 호스트 nginx 를 거친 공개 경로까지 확인한다. 컨테이너만 멀쩡하고 프록시가
  # 어긋난 경우를 잡는다.
  for path in / /api/health /docs; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "https://i15c102.p.ssafy.io$path")"
    [ "$code" = "200" ] || { echo "  공개 경로 $path → $code" >&2; return 1; }
  done
  echo "  공개 경로 / /api/health /docs 모두 200"
}

verify || rollback

log "배포 완료 — $GIT_COMMIT"
docker compose -f "$COMPOSE_FILE" ps
