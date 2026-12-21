FROM node:22-alpine AS build

WORKDIR /dashboard
COPY package.json ./
RUN npm install --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine

# Substitute only the configured API upstream; preserve Nginx runtime variables such as $host and $uri.
ENV NGINX_ENVSUBST_FILTER=^CALYPSA_API_UPSTREAM$

COPY --from=build /dashboard/dist /usr/share/nginx/html
COPY nginx.conf.template /etc/nginx/templates/default.conf.template

EXPOSE 8080
