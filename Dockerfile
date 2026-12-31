FROM python:3.12-slim
WORKDIR /app
COPY bridge_monitor ./bridge_monitor
COPY pyproject.toml README.md ./
# Local/demo use only: the API has no authentication. Do not publish this
# port on an untrusted network.
ENV BRIDGE_HOST=0.0.0.0 BRIDGE_PORT=8773 BRIDGE_DATA=/data/bridge.json
RUN mkdir -p /data && useradd --system --no-create-home appuser \
    && chown -R appuser /app /data
USER appuser
VOLUME ["/data"]
EXPOSE 8773
HEALTHCHECK --interval=30s --timeout=3s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8773/health', timeout=2)"
CMD ["python","-m","bridge_monitor","serve","--seed-demo"]
