FROM ubuntu:24.04

ARG LIBPNG_COMMIT=1de8239f30b0aeda0ae20a5c8f115007aeb6b600

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        autoconf automake ca-certificates clang-18 git libclang-rt-18-dev libtool \
        llvm-18 make python3 zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

ENV CC=clang-18 CXX=clang++-18 PATH=/usr/lib/llvm-18/bin:$PATH

RUN git clone https://github.com/pnggroup/libpng.git /src/libpng \
    && git -C /src/libpng checkout -q ${LIBPNG_COMMIT}

COPY build-libpng.sh /opt/eval/build-libpng.sh
RUN /opt/eval/build-libpng.sh fuzz /out/fuzz \
    && /opt/eval/build-libpng.sh cov /out/cov

COPY run-trials.sh coverage.py summarize.py /opt/eval/
WORKDIR /work
