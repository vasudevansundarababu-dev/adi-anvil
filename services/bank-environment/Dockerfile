ARG BANK_PYTHON_IMAGE
FROM ${BANK_PYTHON_IMAGE}
WORKDIR /opt/bank
COPY server.py fineract.py content_hash.py routing.py ./
COPY catalogs/ ./catalogs/
USER 10001:10001
EXPOSE 8080
CMD ["python", "-u", "server.py"]
