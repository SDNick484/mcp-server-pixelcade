# Optional: the MCP server as a non-root container. The primary deploy is deploy/alpine/ (OpenRC).
#   docker build -f deploy/docker/Dockerfile -t mcp-server-pixelcade .
#   docker run --rm -e PIXELCADE_URL=http://<arcade ip>:8080 mcp-server-pixelcade doctor
#   docker run -d --name pixelcade -p 127.0.0.1:8718:8718 -v pixelcade-data:/data -e MCP_HTTP_BIND=0.0.0.0 \
#     -e PIXELCADE_URL=http://<arcade ip>:8080 -e CF_ACCESS_TEAM_DOMAIN=... -e CF_ACCESS_AUD=... mcp-server-pixelcade
# Binding 0.0.0.0 inside the container requires the Cloudflare Access settings (remote.py refuses otherwise).
# The container needs TCP 8080 to the arcade (pixelweb). There is no discovery step, so no --network host is needed.
FROM python:3.12-alpine AS builder
RUN apk add --no-cache build-base linux-headers
WORKDIR /build
COPY . .
RUN pip wheel --no-cache-dir --wheel-dir=/wheels .

FROM python:3.12-alpine
RUN addgroup -S mcp && adduser -S -G mcp -u 10001 mcp \
    && mkdir /data && chown mcp:mcp /data
WORKDIR /app
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels
USER 10001
# An optional config.json (the same settings as the environment, which wins) is read from here.
ENV PIXELCADE_CONFIG_DIR=/data
VOLUME /data
EXPOSE 8718
# 200 while pixelweb is reachable, 503 while it is not.
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8718/healthz || exit 1
ENTRYPOINT ["mcp-server-pixelcade"]
CMD ["serve", "--http"]
