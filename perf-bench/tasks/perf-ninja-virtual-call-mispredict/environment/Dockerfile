FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        clang \
        cmake \
        libbenchmark-dev \
        python3 \
        python3-pytest \
        tmux \
        asciinema \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# perf-ninja labs are written for clang (some starter files use
# __builtin_unpredictable, the `golden` branch uses clang intrinsic
# patterns, etc). Force clang for both the agent and the frozen reference.
ENV CC=clang
ENV CXX=clang++

# Copy perf-ninja's shared cmake infra and the lab sources.
COPY tools/ /app/tools/
COPY labs/ /app/labs/
COPY bin_args.env /app/bin_args.env
COPY score.sh /usr/local/bin/score

# Symlink /app/lab to the actual lab dir so the agent sees a stable path,
# while CMAKE_CURRENT_SOURCE_DIR resolves through the symlink to the real
# /app/labs/bad_speculation/virtual_call_mispredict path — required by perf-ninja's labs.cmake regex.
RUN ln -s /app/labs/bad_speculation/virtual_call_mispredict /app/lab

# Build the frozen reference binary in-place. Some labs use
# configure_file() to bake absolute data paths into headers, so the build
# must happen inside /app/labs/ where those paths actually exist at run
# time. After copying the binary to /opt/lab_ref, we wipe the build dir —
# the agent will cmake -S . -B build itself against the same source tree.
RUN cd /app/labs/bad_speculation/virtual_call_mispredict \
    && cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build build -j \
    && cp build/lab /opt/lab_ref \
    && rm -rf build

