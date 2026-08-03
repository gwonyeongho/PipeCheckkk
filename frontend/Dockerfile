# node로 빌드하고 결과 정적 파일만 nginx로 넘기는 2단 빌드.
# 호스트 nginx가 TLS와 /api 프록시를 맡으므로 이 컨테이너는 정적 서빙만 한다.

FROM node:20-alpine AS builder

WORKDIR /app

# 의존성 레이어를 소스와 분리해야 락파일이 그대로일 때 재설치를 건너뛴다
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# .env.production 의 VITE_* 가 빌드 타임에 번들로 박힌다. 런타임 주입이 아니므로
# API 주소를 바꾸려면 반드시 이미지를 다시 만들어야 한다.
RUN npm run build

# 배포된 커밋을 컨테이너 밖에서 확인할 수 있어야 스모크 테스트가 "새 버전이 떴는지"를
# 판정할 수 있다. CI가 --build-arg GIT_COMMIT=$(git rev-parse --short HEAD) 로 넘긴다.
ARG GIT_COMMIT=unknown
RUN printf '{"commit":"%s","built_at":"%s"}\n' \
        "$GIT_COMMIT" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    > dist/build-info.json

FROM nginx:alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80
