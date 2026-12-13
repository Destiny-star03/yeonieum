FROM node:24-bookworm-slim AS build
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci
COPY index.html playwright.config.ts tsconfig.json vite.config.ts ./
COPY public/ public/
COPY src/ src/
RUN npm run build

FROM caddy:2.11.9-alpine AS web
COPY --from=build /app/dist/ /srv/

FROM web AS sandbox
COPY Caddyfile.sandbox /etc/caddy/Caddyfile

FROM web AS server-pc
