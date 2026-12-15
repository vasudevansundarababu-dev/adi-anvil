# The grading image for custom Python evaluators. Built offline from the pinned local Python runtime that the
# VAL image already uses: docker build --network=none --pull=false -t rlgym-local/custom-python:1 .
ARG RUNTIME=python@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e
FROM ${RUNTIME}
COPY harness.py /app/harness.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["python", "-I", "/app/harness.py"]
LABEL ai.adi-labs.custom-python.version="1"
