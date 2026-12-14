ARG base_runner_image=gcr.io/oss-fuzz-base/base-runner:latest
FROM ${base_runner_image}

RUN apt-get update \
    && apt-get install -y --no-install-recommends unzip \
    && rm -rf /var/lib/apt/lists/*

COPY --from=libcrs . /opt/libCRS
RUN /opt/libCRS/install.sh --cli

COPY bin/run_fuzzer /usr/local/bin/run_fuzzer
ENTRYPOINT ["/usr/local/bin/run_fuzzer"]
