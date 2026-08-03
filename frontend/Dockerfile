# --- build stage ---
FROM node:20-alpine AS build
WORKDIR /app

# package.json / package-lock.json 먼저 COPY해서 의존성 레이어를 캐시한다.
COPY package.json package-lock.json ./
RUN npm ci

# .env.production은 git에 이미 커밋되어 있고 VITE_API_BASE_URL=/api(상대경로)라
# 별도 build ARG 없이 그대로 사용한다.
COPY . .
RUN npm run build

# --- serve stage ---
FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
