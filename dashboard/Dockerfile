FROM node:22-alpine AS build

WORKDIR /dashboard
COPY package.json ./
RUN npm install --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine

USER root
RUN apk add --no-cache gettext-envsubst \
    && mkdir -p /etc/nginx/templates \
    && chown -R 101:101 /etc/nginx/conf.d /etc/nginx/templates

COPY --from=build /dashboard/dist /usr/share/nginx/html
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY docker-entrypoint.sh /usr/local/bin/calypsa-dashboard-entrypoint
RUN chmod 0755 /usr/local/bin/calypsa-dashboard-entrypoint

USER 101
ENTRYPOINT ["/usr/local/bin/calypsa-dashboard-entrypoint"]
CMD ["nginx", "-g", "daemon off;"]

EXPOSE 8080
