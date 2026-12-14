# MiVB SMDR collector - container image
# Build:  docker compose build      (or: docker build -t mivb-smdr:1.6.2 .)
FROM python:3.12-slim

ARG VERSION=1.6.2
LABEL org.opencontainers.image.title="MiVB SMDR Collector" \
      org.opencontainers.image.description="Collects MiVoice Business SMDR call records; web search page and Google Sheets call log" \
      org.opencontainers.image.version="${VERSION}"

# tzdata so TZ=America/Chicago etc. works (SMDR times are local to the MiVB)
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin smdr \
 && mkdir -p /data /app \
 && chown smdr:smdr /data

COPY mivb_smdr.py default-logo.png /app/
COPY smdr /usr/local/bin/smdr
RUN chmod 755 /usr/local/bin/smdr /app/mivb_smdr.py

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    TZ=America/Chicago

USER smdr
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
  CMD ["python", "/app/mivb_smdr.py", "health"]

ENTRYPOINT ["python", "/app/mivb_smdr.py"]
CMD ["run"]
