FROM mcr.microsoft.com/dotnet/sdk:8.0
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
ENV DOTNET_CLI_HOME=/tmp DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 DOTNET_CLI_TELEMETRY_OPTOUT=1 NUGET_PACKAGES=/opt/nuget
COPY harness.py /opt/sdlc/harness.py
COPY manifests/ /opt/restore/
RUN --mount=type=secret,id=nuget_config \
    set -e; \
    mkdir -p /opt/nuget; \
    NUGET_CONFIG_FLAG=""; \
    if [ -f /run/secrets/nuget_config ]; then \
        cp /run/secrets/nuget_config /tmp/nuget.config; \
        NUGET_CONFIG_FLAG="--configfile /tmp/nuget.config"; \
    fi; \
    SLN_FILES="$(find /opt/restore -name '*.sln' | sort)"; \
    if [ -n "$SLN_FILES" ]; then \
        printf '%s\n' "$SLN_FILES" | while IFS= read -r sln; do \
            dotnet restore "$sln" --packages /opt/nuget ${NUGET_CONFIG_FLAG}; \
        done; \
    else \
        find /opt/restore -name '*.csproj' | sort | while IFS= read -r proj; do \
            dotnet restore "$proj" --packages /opt/nuget ${NUGET_CONFIG_FLAG}; \
        done; \
    fi; \
    chmod -R a+rX /opt/nuget; \
    rm -f /tmp/nuget.config
USER 10001:10001
ENTRYPOINT ["python3", "/opt/sdlc/harness.py"]
LABEL org.sdlc.runtime="dotnet-xunit-v1"
