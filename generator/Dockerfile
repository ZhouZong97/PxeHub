FROM node:22-alpine AS web-build
WORKDIR /build/web
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM debian:trixie-slim AS winpe-build
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends gcc-mingw-w64-x86-64 && rm -rf /var/lib/apt/lists/*
COPY winpe_tools/pppfetch.c ./
RUN x86_64-w64-mingw32-gcc -O2 -s -municode pppfetch.c -o pppfetch.exe -lwinhttp

FROM python:3.12-slim
WORKDIR /srv/generator
RUN apt-get update && apt-get install -y --no-install-recommends xorriso 7zip wimtools && rm -rf /var/lib/apt/lists/* && 7z i >/dev/null
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends cifs-utils nfs-common sbsigntool && rm -rf /var/lib/apt/lists/*
COPY app ./app
COPY --from=web-build /build/app/platform_web ./app/platform_web
COPY --from=winpe-build /build/pppfetch.exe ./app/data/pppfetch.exe
EXPOSE 8090
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
