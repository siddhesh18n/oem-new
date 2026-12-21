# ───────────── Tier 1: web tier (static files, rate limits, proxy to Django) ─────────────
FROM nginx:1.27-alpine
RUN rm -f /etc/nginx/conf.d/default.conf
COPY default.conf /etc/nginx/conf.d/default.conf
COPY proxy_params.inc /etc/nginx/proxy_params.inc
COPY admin_access.inc /etc/nginx/admin_access.inc
EXPOSE 80
