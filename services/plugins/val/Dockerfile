# Build with the pinned source archive and the locally prepared compiler image.
ARG TOOLCHAIN=m1-val-toolchain:bookworm
ARG RUNTIME=python:3.12-slim-bookworm
FROM ${TOOLCHAIN} AS build
COPY val.tar.gz /src/val.tar.gz
RUN echo '8bff4df65753b6f1e97788cd7a5c1e168acef6d2ae71aa64e2abb45f21b8df57  /src/val.tar.gz' | sha256sum -c - \
    && tar -xf /src/val.tar.gz --strip-components=1 -C /src \
    && cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /build --target Validate --parallel 4

FROM ${RUNTIME}
COPY --from=build /build/bin/Validate /usr/local/bin/Validate
COPY --from=build /build/bin/libVAL.so /usr/local/lib/libVAL.so
COPY validate-plan /usr/local/bin/validate-plan
RUN chmod 0755 /usr/local/bin/validate-plan && ldconfig
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/validate-plan"]
