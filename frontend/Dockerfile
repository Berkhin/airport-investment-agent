# ---------------------------------------------------------------------------
# Airport Investment Agent - frontend image
# Multi-stage: build the Vite bundle with Node 22, then serve it with nginx
# (which also proxies /api/ to the backend service).
# ---------------------------------------------------------------------------
FROM node:22-alpine AS build

WORKDIR /app

# Install dependencies first for better layer caching.
COPY package.json package-lock.json ./
RUN npm ci

# Build the production bundle.
COPY . .
RUN npm run build

# ---------------------------------------------------------------------------
FROM nginx:alpine

# SPA + /api proxy configuration.
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Static bundle from the build stage.
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
