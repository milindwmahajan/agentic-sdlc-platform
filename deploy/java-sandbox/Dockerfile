FROM maven:3.9.9-eclipse-temurin-21-alpine
RUN apk add --no-cache python3
ENV MAVEN_OPTS="-Xmx1024m"
COPY harness.py /opt/sdlc/harness.py
COPY manifests/ /opt/restore/
RUN --mount=type=secret,id=maven_settings \
    set -e; \
    mkdir -p /opt/m2; \
    if [ -f /opt/restore/pom.xml ]; then \
        if [ -f /run/secrets/maven_settings ]; then \
            mvn -B -s /run/secrets/maven_settings -f /opt/restore/pom.xml dependency:go-offline -Dmaven.repo.local=/opt/m2; \
        else \
            mvn -B -f /opt/restore/pom.xml dependency:go-offline -Dmaven.repo.local=/opt/m2; \
        fi; \
    fi; \
    chmod -R a+rX /opt/m2
USER 10001:10001
ENTRYPOINT ["python3", "/opt/sdlc/harness.py"]
LABEL org.sdlc.runtime="java-maven-junit-v1"
