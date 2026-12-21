FROM node:22-bookworm-slim
WORKDIR /opt/specforge-node
COPY node/package.json node/package-lock.json ./
RUN npm ci --no-audit --no-fund && ln -s /opt/specforge-node/node_modules /node_modules
USER 1000:1000
