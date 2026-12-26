# Base image for chassis labs. Built once per machine by scripts/chassis.py (never by hand):
#   python3 scripts/chassis.py ensure
# The build context is staged by that script: this directory plus the design kit's CSS and icons.
# Labs start FROM this image, so a lab build only copies its own src/ and public/.

FROM node:22-bookworm-slim AS deps
WORKDIR /chassis
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 make g++ \
 && rm -rf /var/lib/apt/lists/*
COPY package.json package-lock.json ./
ENV npm_config_build_from_source=true
RUN npm ci --omit=dev --no-audit --no-fund

FROM node:22-bookworm-slim
ENV NODE_ENV=production \
    APP_PORT=3000 \
    NODE_PATH=/chassis/node_modules
WORKDIR /chassis
COPY --from=deps /chassis/node_modules ./node_modules
COPY package.json ./
COPY lib ./lib
RUN chmod 0755 /chassis/lib/boot.sh
COPY bin ./bin
COPY views ./views
COPY kit ./kit
WORKDIR /lab
