ARG BANK_PYTHON_IMAGE
FROM ${BANK_PYTHON_IMAGE}
WORKDIR /opt/bank
COPY server.py fineract.py content_hash.py routing.py reads.py query_views.py sqlquery.py names.py ./
COPY catalogs/ ./catalogs/
COPY domain_models/ ./domain_models/
USER 10001:10001
EXPOSE 8080
CMD ["python", "-u", "server.py"]
