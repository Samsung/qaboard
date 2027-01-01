# Built from the repository's root, so the docs can show repository files (<RepoFile path="...">, e.g.
# charts/qaboard/kind.yaml) and check the shot ids (docs-media/shots.yaml). Dockerfile.dockerignore keeps the rest of
# the repository out of the build context.
#   docker build -f website/Dockerfile .
# Stages:
# - dev: node_modules and the sources, used by development.yml (`yarn start`)
# - build: the static site
# - production (default): only the site, copied to the /builds volume served by nginx
# Named build context:
# - site-config: your site's folder in your site directory, whose site-docs/ are built in with QABOARD_SITE, given by
#   your overlay (`additional_contexts`, see deployments/example/example.yml). Without it, the empty stage below.
FROM scratch AS site-config

FROM node:24-alpine AS dev
WORKDIR /website

# Proxy/cert configuration — no-ops when args are empty (open-source builds)
ARG PROXY_URL=""
ARG NO_PROXY=""

ENV HTTP_PROXY=${PROXY_URL} http_proxy=${PROXY_URL} \
    HTTPS_PROXY=${PROXY_URL} https_proxy=${PROXY_URL} \
    NO_PROXY=${NO_PROXY}

ARG NODE_TLS_REJECT_UNAUTHORIZED=""
ENV NODE_TLS_REJECT_UNAUTHORIZED=${NODE_TLS_REJECT_UNAUTHORIZED}

# No toolchain (g++, make, python3...): the dependencies have no native code to compile
RUN if [ -n "$PROXY_URL" ]; then \
      yarn config set strict-ssl false; \
    fi

# RUN npm install -g yarn

# In the past we had ulimit issues and "ulimit -n 2000 &&"
COPY website/package.json website/yarn.lock ./
# we try multiple times to work around network issues...
RUN --mount=type=cache,target=/usr/local/share/.cache/yarn \
    yarn install --frozen-lockfile --network-timeout 100000 || \
    yarn install --frozen-lockfile --network-timeout 100000 || \
    yarn install --frozen-lockfile --network-timeout 100000
# The files outside website/ keep their place relative to it (/website/../charts/...)
COPY charts/ /charts/
COPY deployments/quickstart/compose.yml /deployments/quickstart/compose.yml
COPY examples/ /examples/
COPY docs-media/shots.yaml /docs-media/shots.yaml
# the pictures shown until planned shots are captured (docs-media/README.md, "Stand-ins"): the shot list names them
COPY docs-media/standins/ /docs-media/standins/
COPY qaboard/schemas/ /qaboard/schemas/
# the HTTP API's reference is made from it (plugins/reference)
COPY backend/backend/openapi.yaml /backend/backend/openapi.yaml
COPY website/ ./

# On the website we have algolia for the search, but the baseURL (/qaboard) is different than
# when running from the application (/docs). So we don't use algolia for the app...
# RUN yarn run swizzle docusaurus-lunr-search SearchBar
ENV QABOARD_DOCS_FOR_WEBAPP=true
ARG QABOARD_URL
ENV QABOARD_URL=$QABOARD_URL
# Adds the docs for the users of your site: the site-docs/ of the site-config build context (your site's folder),
# copied where docusaurus.config.ts also looks, website/site-docs/$QABOARD_SITE/
ARG QABOARD_SITE=""
ENV QABOARD_SITE=$QABOARD_SITE
RUN --mount=type=bind,from=site-config,target=/site-config \
    if [ -n "$QABOARD_SITE" ] && [ -f /site-config/site-docs/_site.json ]; then \
      rm -rf "site-docs/$QABOARD_SITE" && mkdir -p site-docs && cp -r /site-config/site-docs "site-docs/$QABOARD_SITE"; \
    fi
# The build downloads the docs' screenshots and clips (docs-media/README.md): without network access, set
# QABOARD_MEDIA=placeholder, or QABOARD_MEDIA_BASE_URL to a mirror of the media bucket. When a proxy blocks some files
# (e.g. videos), QABOARD_MEDIA_MISSING=remote has readers load those shots from the bucket (or the mirror), or
# QABOARD_MEDIA_MISSING=placeholder renders them as placeholders, instead of failing the build
ARG QABOARD_MEDIA=""
ARG QABOARD_MEDIA_BASE_URL=""
ARG QABOARD_MEDIA_MISSING=""
ENV QABOARD_MEDIA=$QABOARD_MEDIA QABOARD_MEDIA_BASE_URL=$QABOARD_MEDIA_BASE_URL QABOARD_MEDIA_MISSING=$QABOARD_MEDIA_MISSING


FROM dev AS build
RUN yarn build


# Only rsync and the site: the same small base as the web app's image, so they share its layers
FROM alpine:3.24 AS production

# Proxy configuration — needed for apk add rsync. Behind a proxy, use HTTP repos (SIRC's proxy breaks HTTPS/SSL)
ARG PROXY_URL=""
RUN if [ -n "$PROXY_URL" ]; then \
      sed -i 's/https/http/g' /etc/apk/repositories; \
    fi && \
    http_proxy="$PROXY_URL" https_proxy="$PROXY_URL" apk add --no-cache rsync

# When upgrading, we want to enable clients to continue using a previous bundle
# without the application crashing and asking for a refresh
# The strategy is to server the application from a named volume at
VOLUME /builds
# When we start the app, we  copy the bundle over there and ensure new clients
# get the new version.
WORKDIR /website
COPY --from=build /website/build build
CMD ["rsync", "-r", "build/", "/builds"]
