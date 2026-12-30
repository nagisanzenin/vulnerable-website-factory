FROM python@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc
WORKDIR /app
COPY orch ./orch
COPY catalogue ./catalogue
RUN mkdir /data && chown 65534:65534 /data && chmod 700 /data
USER 65534:65534
ENV ORCH_DATA=/data PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "-m", "orch"]
