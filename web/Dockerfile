# The PhotonVox web app: the static bundle built with Node, served by unprivileged nginx (the PhotonID directory's pattern). Nothing Node-related
# ships in the final image. The context is the repo root (docker-compose.yml), so the build can read @photonvox/calling's source beside web/
# (docs/A1-PLAN.md D17, option B); the root .dockerignore lets in only web/ and packages/calling/src. The design system is vendored into
# web/src/ (photon-ui's scripts/sync-vendored.mjs).
FROM node:22.23.3-slim@sha256:3ed98443660ff48413b5af19ecefce3b9d50845a901a43420d47cc63a9fddbe9 AS build
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
# web/vite.config.ts and web/tsconfig.app.json resolve @photonvox/calling to ../packages/calling/src.
COPY packages/calling/src /app/packages/calling/src
# Vite bakes these into the bundle at build time, not at run time. They are public values (they end up in the page).
ARG VITE_API_URL
ARG VITE_OIDC_ISSUER
ARG VITE_OIDC_CLIENT_ID
ARG VITE_OIDC_AUDIENCE_PROJECT
ARG VITE_DIRECTORY_APP_URL
ARG VITE_DIRECTORY_API_URL
ARG VITE_DIRECTORY_AUDIENCE_PROJECT
# The vox-gateways the browser softphone may connect to: wss://host[:port], separated by spaces or commas (docs/A1-PLAN.md §13.4). The app
# checks a line's gateway against it, and the CSP below is written from the same value. Empty (the default): no browser calling.
ARG VITE_GATEWAY_ORIGINS
ENV VITE_API_URL=$VITE_API_URL VITE_OIDC_ISSUER=$VITE_OIDC_ISSUER VITE_OIDC_CLIENT_ID=$VITE_OIDC_CLIENT_ID \
    VITE_OIDC_AUDIENCE_PROJECT=$VITE_OIDC_AUDIENCE_PROJECT VITE_DIRECTORY_APP_URL=$VITE_DIRECTORY_APP_URL \
    VITE_DIRECTORY_API_URL=$VITE_DIRECTORY_API_URL VITE_DIRECTORY_AUDIENCE_PROJECT=$VITE_DIRECTORY_AUDIENCE_PROJECT \
    VITE_GATEWAY_ORIGINS=$VITE_GATEWAY_ORIGINS
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03
ARG VITE_API_URL
ARG VITE_OIDC_ISSUER
ARG VITE_DIRECTORY_API_URL=https://api.account.photonind.com
ARG VITE_GATEWAY_ORIGINS
ARG BUILD_SHA=unknown
LABEL org.opencontainers.image.revision=$BUILD_SHA org.opencontainers.image.title="PhotonVox web"
COPY --from=build /app/web/dist /usr/share/nginx/html
COPY web/nginx.conf /etc/nginx/conf.d/default.conf
# The Content-Security-Policy allows calls only to the API's own origin, PhotonID (sign-in), the directory's API (the app switcher's list) and
# the vox-gateways (the softphone's WebSockets); all known only at build time. A gateway origin that is not wss://host[:port] (lower case) fails
# the build: it would otherwise be written into the policy as it is. The host is a name or an IPv4 address: a CSP source cannot hold an IPv6
# one, and vox-api's set-gateway refuses a device URL with one (docs/A1-PLAN.md §13.4).
USER root
RUN set -f \
    && API_ORIGIN="$(echo "${VITE_API_URL:-http://localhost:8113}" | sed -E 's#^([a-z]+://[^/]+).*#\1#')" \
    && OIDC_ORIGIN="$(echo "${VITE_OIDC_ISSUER:-}" | sed -E 's#^([a-z]+://[^/]+).*#\1#')" \
    && DIRECTORY_ORIGIN="$(echo "${VITE_DIRECTORY_API_URL:-}" | sed -E 's#^([a-z]+://[^/]+).*#\1#')" \
    && GATEWAY_ORIGINS="$(echo "${VITE_GATEWAY_ORIGINS:-}" | tr ',' ' ' | xargs)" \
    && for o in $GATEWAY_ORIGINS; do echo "$o" | grep -Eqx 'wss://[a-z0-9.-]+(:[0-9]{1,5})?' \
         || { echo "VITE_GATEWAY_ORIGINS: '$o' is not wss://host[:port]" >&2; exit 1; }; done \
    && sed -i "s#__API_ORIGIN__#${API_ORIGIN}#g; s#__OIDC_ORIGIN__#${OIDC_ORIGIN}#g; s#__DIRECTORY_ORIGIN__#${DIRECTORY_ORIGIN}#g; s#__GATEWAY_ORIGINS__#${GATEWAY_ORIGINS}#g" /etc/nginx/conf.d/default.conf
USER 101
EXPOSE 8080
