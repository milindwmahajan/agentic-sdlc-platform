FROM node:22.14.0-alpine
COPY harness.cjs /opt/sdlc/harness.cjs
COPY node_modules/ /opt/deps/node_modules/
USER 10001:10001
ENTRYPOINT ["node", "/opt/sdlc/harness.cjs"]
LABEL org.sdlc.runtime="angular-vitest-v1"
