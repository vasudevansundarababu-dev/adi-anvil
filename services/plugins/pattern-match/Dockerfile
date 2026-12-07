ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY verifier.py /app/verifier.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001
ENTRYPOINT ["python", "/app/verifier.py"]
LABEL ai.adi-labs.verifier-plugin.id="pattern-match" ai.adi-labs.verifier-plugin.version="1.0.0"
