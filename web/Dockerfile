# Observatorio Marino y Costero — web (React + TypeScript), servida con nginx.
#
# Etapa 1: compila con Node 22 (Vite 7 pide ^20.19 o >=22.12; node:18 no sirve).
# Etapa 2: nginx sin root, solo archivos estáticos. Los datos NO van en la imagen:
#          se montan en /datos (solo lectura) desde public/ del pipeline.
#
#   docker compose build web
#   docker compose up -d web        → http://localhost:8080
#
# Mapa base / variables de Vite: se leen de web/.env.production al compilar
# (VITE_TILES_URL, VITE_TILES_ATRIBUCION). Si se cambia el host de tiles,
# hay que cambiar también img-src en nginx.conf.

FROM node:22-bookworm-slim AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --from=build /web/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
