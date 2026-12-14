ARG base_runner_image=gcr.io/oss-fuzz-base/base-runner:latest
FROM ${base_runner_image}

COPY --from=libcrs . /opt/libCRS
RUN /opt/libCRS/install.sh --cli

WORKDIR /opt/decoder-hunter
COPY pyproject.toml ./
COPY generators ./generators
COPY agent ./agent
COPY bin/run_agent /usr/local/bin/run_agent

ENV PYTHONPATH=/opt/decoder-hunter PYTHONUNBUFFERED=1
ENTRYPOINT ["/usr/local/bin/run_agent"]
