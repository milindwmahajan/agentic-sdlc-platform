# Same compact Node version used by the dashboard; no npm/apk install or network RUN.
FROM node:22.14.0-alpine
COPY harness.cjs reporter.cjs /opt/sdlc/
COPY typescript/ /opt/typescript/
COPY node_modules/ /opt/deps/node_modules/
USER 10001:10001
ENTRYPOINT ["node", "/opt/sdlc/harness.cjs"]
LABEL org.sdlc.runtime="node-typescript-v1"
