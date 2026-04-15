FROM ubuntu:24.04 AS builder
ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential clang ca-certificates git && rm -rf /var/lib/apt/lists/*

# Clone drogalis SPSC-Queue for oracle reference binary
RUN git clone --depth 1 https://github.com/drogalis/SPSC-Queue.git /tmp/dro

# Copy benchmark harness and build the oracle reference binary
COPY benchmark.cpp oracle_wrapper.h /build/
RUN clang++ -O3 -std=c++20 -march=native \
    -I/tmp/dro/include \
    -DUSE_ORACLE_QUEUE=1 \
    -o /build/benchmark_ref benchmark.cpp -lpthread

# ---- Final image: no drogalis source, no oracle_wrapper source ----
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential clang cmake python3 python3-pytest \
    tmux ca-certificates && rm -rf /var/lib/apt/lists/*

ENV CC=clang
ENV CXX=clang++

# Copy only the stripped oracle binary — no source code, execute-only
COPY --from=builder /build/benchmark_ref /opt/benchmark_ref
RUN chmod 111 /opt/benchmark_ref

# Copy the agent's starting files
COPY benchmark.cpp reference_queue.h spsc_queue.h score.sh /app/

COPY score.sh /usr/local/bin/score
RUN chmod +x /usr/local/bin/score
