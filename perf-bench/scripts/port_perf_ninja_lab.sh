#!/bin/bash
# Port a perf-ninja lab into a Harbor task.
#
# Usage:  port_perf_ninja_lab.sh <category> <lab_name>
# Example: port_perf_ninja_lab.sh core_bound vectorization_1
#
# Reads from /tmp/perf-ninja (main + golden branches), writes a Harbor task
# at <repo>/perf-ninja-<lab-name-kebab> with:
#   environment/labs/<cat>/<lab>/   unmodified lab from main
#   environment/tools/              perf-ninja tools/ for labs.cmake
#   environment/Dockerfile          builds pristine ref into /opt/lab_ref
#   solution/optimized/             only the files that golden changed
#   tests/test.sh, tests/test_outputs.py, solution/solve.sh, task.toml, etc.

set -euo pipefail

# Override via env if your checkout lives elsewhere.
: "${PERF_NINJA:=/tmp/perf-ninja}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${PERF_BENCH_ROOT:=$(cd "$SCRIPT_DIR/.." && pwd)}"
: "${TASKS_DIR:=$PERF_BENCH_ROOT/tasks}"

if [[ $# -ne 2 ]]; then
  echo "usage: $0 <category> <lab_name>" >&2
  exit 2
fi

CATEGORY="$1"
LAB="$2"
LAB_REL="labs/$CATEGORY/$LAB"

if [[ ! -d "$PERF_NINJA/$LAB_REL" ]]; then
  echo "lab dir not found: $PERF_NINJA/$LAB_REL" >&2
  exit 1
fi

# kebab-case task dir suffix
LAB_KEBAB=$(echo "$LAB" | tr '_' '-')
TASK_NAME="perf-ninja-$LAB_KEBAB"
TASK_DIR="$TASKS_DIR/$TASK_NAME"

echo ">>> porting $LAB_REL -> $TASK_DIR"

# Clean and recreate
rm -rf "$TASK_DIR"
mkdir -p "$TASK_DIR/environment/labs/$CATEGORY" \
         "$TASK_DIR/solution/optimized" \
         "$TASK_DIR/tests"

# Copy lab sources from main
git -C "$PERF_NINJA" checkout main --quiet
cp -r "$PERF_NINJA/$LAB_REL" "$TASK_DIR/environment/labs/$CATEGORY/$LAB"
cp -r "$PERF_NINJA/tools" "$TASK_DIR/environment/tools"

# Patch tools/labs.cmake: replace -march=native (which uses the build-host
# CPU features) with -march=x86-64-v3 on x86. Modal's build sandbox may use
# a beefier CPU than the run sandbox, causing SIGILL at runtime when the
# ref binary uses AVX512 instructions the run host doesn't have. v3 is
# AVX2 baseline and runs on every Modal machine.
python3 - "$TASK_DIR/environment/tools/labs.cmake" <<'PY'
import re, sys
p = sys.argv[1]
src = open(p).read()
# Wrap the -O3 -march=native replacement so it's architecture-aware.
new = src.replace(
    'set(CMAKE_C_FLAGS "-O3 -march=native ${CMAKE_C_FLAGS}")',
    '''if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|amd64|AMD64")
    set(CMAKE_C_FLAGS "-O3 -march=x86-64-v3 ${CMAKE_C_FLAGS}")
  else()
    set(CMAKE_C_FLAGS "-O3 -march=native ${CMAKE_C_FLAGS}")
  endif()''',
)
if new == src:
    sys.stderr.write("WARNING: labs.cmake -march=native patch did not apply\n")
open(p, 'w').write(new)
PY

# Patch CMakeLists.txt: replace the regex-based include of tools/labs.cmake
# with a direct include of /app/tools/labs.cmake. The regex in upstream
# matches on CMAKE_CURRENT_SOURCE_DIR containing "/labs/", which breaks when
# the source path is /app/lab (a symlink we create below) — and we can't
# force cmake's -S . to canonicalize. Patching is simpler than fighting it.
# dep_chains_2 uses -fno-slp-vectorize (clang flag); our container uses gcc
# which spells it -fno-tree-slp-vectorize. Rewrite it so both compilers work.
if [[ "$LAB" == "dep_chains_2" ]]; then
  sed -i.bak 's/-fno-slp-vectorize/-fno-tree-slp-vectorize/g' \
    "$TASK_DIR/environment/labs/$CATEGORY/$LAB/CMakeLists.txt"
  rm -f "$TASK_DIR/environment/labs/$CATEGORY/$LAB/CMakeLists.txt.bak"
fi

LAB_CMAKE="$TASK_DIR/environment/labs/$CATEGORY/$LAB/CMakeLists.txt"
LAB_ABS="/app/labs/$CATEGORY/$LAB"
python3 - "$LAB_CMAKE" "$LAB_ABS" "$TASK_DIR" <<'PY'
import re, sys
cmake_path, lab_abs, task_dir = sys.argv[1], sys.argv[2], sys.argv[3]
raw_src = open(cmake_path).read()
# Strip CMake line comments so we don't parse set() inside commented-out blocks.
src = "\n".join(re.sub(r'#.*$', '', line) for line in raw_src.splitlines())

# Patch the regex-include in the original file (preserve comments) so we
# don't depend on CMAKE_CURRENT_SOURCE_DIR path.
patched_raw = re.sub(
    r'string\(REGEX MATCH[^\n]*\n\s*include\(\$\{CMAKE_MATCH_1\}/tools/labs\.cmake\)',
    'include(/app/tools/labs.cmake)',
    raw_src,
)
if patched_raw == raw_src:
    sys.stderr.write(f"WARNING: did not patch include line in {cmake_path}\n")
open(cmake_path, 'w').write(patched_raw)
new = src  # used by extract_args below (comment-stripped version)

# Extract VALIDATE_ARGS / LAB_ARGS if present; CMake's set() with multiple
# quoted args is treated as a ;-joined list. We flatten into space-separated.
# Recursively expand ${VAR} references using other set() values in the file.
def build_vars():
    vars = {"CMAKE_CURRENT_SOURCE_DIR": lab_abs}
    for m in re.finditer(r'set\s*\(\s*(\w+)\s+(.*?)\)', new, re.DOTALL):
        name, body = m.group(1), m.group(2).strip()
        # Single value case: take first quoted/bare token.
        toks = re.findall(r'"([^"]*)"|(\S+)', body)
        flat = [a or b for a, b in toks]
        if len(flat) == 1:
            vars[name] = flat[0]
    return vars

def expand(s, vars, depth=0):
    if depth > 10:
        return s
    def repl(m):
        return vars.get(m.group(1), m.group(0))
    new_s = re.sub(r'\$\{(\w+)\}', repl, s)
    if new_s != s:
        return expand(new_s, vars, depth + 1)
    return new_s

def extract_args(var):
    m = re.search(rf'set\s*\(\s*{var}\s+(.*?)\)', new, re.DOTALL)
    if not m:
        return ""
    body = m.group(1).strip()
    toks = re.findall(r'"([^"]*)"|(\S+)', body)
    flat = [a or b for a, b in toks]
    vars = build_vars()
    return " ".join(expand(t, vars) for t in flat)

v = extract_args("VALIDATE_ARGS")
l = extract_args("LAB_ARGS")

# Write an env file with the args. Empty string if not set — test_outputs.py
# reads these and passes to the respective binary.
env_path = f"{task_dir}/environment/bin_args.env"
with open(env_path, "w") as fh:
    fh.write(f"VALIDATE_ARGS={v}\n")
    fh.write(f"LAB_ARGS={l}\n")
print(f"bin_args: VALIDATE_ARGS={v!r} LAB_ARGS={l!r}", file=sys.stderr)
PY

# Figure out which files golden changed, copy those golden versions into solution/optimized/
DIFFED=$(git -C "$PERF_NINJA" diff --name-only main golden -- "$LAB_REL")
if [[ -z "$DIFFED" ]]; then
  echo "WARNING: no diff between main and golden for $LAB_REL — oracle will be empty" >&2
fi

# Determinism patch: some upstream labs seed with std::random_device, so the
# reference binary and the agent binary see different inputs on each run.
# That's unfair for input-shape-sensitive labs (e.g. branch prediction).
# Patch init.cpp + validate.cpp (if present) to use a fixed seed.
LAB_DIR="$TASK_DIR/environment/labs/$CATEGORY/$LAB"
for f in "$LAB_DIR/init.cpp" "$LAB_DIR/validate.cpp"; do
  [[ -f "$f" ]] || continue
  python3 - "$f" <<'PY'
import re, sys
p = sys.argv[1]
src = open(p).read()
original = src
# Remove random_device declarations (various names: r, rd, etc.)
src = re.sub(r'[ \t]*std::random_device\s+\w+\s*;\s*\n', '', src)
# Replace engine-constructed-from-random-device with fixed seed
src = re.sub(r'(std::default_random_engine\s+\w+)\(\s*\w+\s*\(\s*\)\s*\)',
             r'\1(0xC0FFEEULL)', src)
src = re.sub(r'(std::mt19937(?:_64)?\s+\w+)\(\s*\w+\s*\(\s*\)\s*\)',
             r'\1(0xC0FFEEULL)', src)
if src != original:
    open(p, 'w').write(src)
    print(f"patched determinism in {p}", file=sys.stderr)
PY
done

git -C "$PERF_NINJA" checkout golden --quiet
for rel in $DIFFED; do
  # rel is like "labs/core_bound/foo/solution.cpp"
  base=$(basename "$rel")
  # skip README changes — oracle shouldn't touch docs
  if [[ "$base" == "README.md" ]]; then
    continue
  fi
  cp "$PERF_NINJA/$rel" "$TASK_DIR/solution/optimized/$base"
done
git -C "$PERF_NINJA" checkout main --quiet

# task.toml
cat > "$TASK_DIR/task.toml" <<EOF
schema_version = "1.1"
name = "liang/$TASK_NAME"
description = "perf-ninja $CATEGORY/$LAB — optimize to beat the reference binary"

[environment]
cpus = 2
memory_mb = 2048
build_timeout_sec = 900
allow_internet = false
EOF

# instruction.md
cat > "$TASK_DIR/instruction.md" <<EOF
# perf-ninja: $LAB

Optimize the code in \`/app/lab/\` so that the benchmark binary \`lab\` runs faster than the frozen reference at \`/opt/lab_ref\`.

See \`/app/lab/README.md\` for what this lab is about and what kind of optimization is expected.

## Build
\`\`\`
cd /app/lab
rm -rf build
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
\`\`\`
This produces \`./build/lab\` (benchmark) and \`./build/validate\` (correctness).

## Rules
- Do not modify \`bench.cpp\` or \`validate.cpp\`.
- \`./build/validate\` must exit zero — the verifier gates on correctness first.
- The reward is \`ref_time / agent_time\` (raw speedup, uncapped). Anything >1 is a win; 0 means the correctness gate failed.
EOF

# Dockerfile
cat > "$TASK_DIR/environment/Dockerfile" <<DOCKERFILE
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /app

RUN apt-get update \\
    && apt-get install -y --no-install-recommends \\
        build-essential \\
        clang \\
        libomp-dev \\
        cmake \\
        libbenchmark-dev \\
        python3 \\
        python3-pytest \\
        tmux \\
        asciinema \\
        ca-certificates \\
    && rm -rf /var/lib/apt/lists/*

# perf-ninja labs are written for clang (some starter files use
# __builtin_unpredictable, the \`golden\` branch uses clang intrinsic
# patterns, etc). Force clang for both the agent and the frozen reference.
ENV CC=clang
ENV CXX=clang++

# Copy perf-ninja's shared cmake infra and the lab sources.
COPY tools/ /app/tools/
COPY labs/ /app/labs/
COPY bin_args.env /app/bin_args.env

# Symlink /app/lab to the actual lab dir so the agent sees a stable path,
# while CMAKE_CURRENT_SOURCE_DIR resolves through the symlink to the real
# /app/labs/$CATEGORY/$LAB path — required by perf-ninja's labs.cmake regex.
RUN ln -s /app/labs/$CATEGORY/$LAB /app/lab

# Build the frozen reference binary in-place. Some labs use
# configure_file() to bake absolute data paths into headers, so the build
# must happen inside /app/labs/ where those paths actually exist at run
# time. After copying the binary to /opt/lab_ref, we wipe the build dir —
# the agent will cmake -S . -B build itself against the same source tree.
RUN cd /app/labs/$CATEGORY/$LAB \\
    && cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \\
    && cmake --build build -j \\
    && cp build/lab /opt/lab_ref \\
    && rm -rf build
DOCKERFILE

# docker-compose override for cpuset + perf caps
cat > "$TASK_DIR/environment/docker-compose.yaml" <<'EOF'
services:
  main:
    cpuset: "0,1"
    cap_add:
      - SYS_ADMIN
      - SYS_NICE
      - PERFMON
    security_opt:
      - seccomp:unconfined
    ulimits:
      memlock: -1
EOF

# solve.sh — oracle copies every file in solution/optimized/ into /app/lab/
cat > "$TASK_DIR/solution/solve.sh" <<'EOF'
#!/bin/bash
set -euo pipefail
for f in /solution/optimized/*; do
  [[ -e "$f" ]] || continue
  name=$(basename "$f")
  cp "$f" "/app/lab/$name"
  echo "installed $name"
done
echo "Oracle solution installed."
EOF
chmod +x "$TASK_DIR/solution/solve.sh"

# tests/test.sh — read from the template dir (not from a sibling task, since
# re-porting a task would wipe its own tests dir before the copy happens).
cp "$SCRIPT_DIR/task_template/test.sh" "$TASK_DIR/tests/test.sh"
cp "$SCRIPT_DIR/task_template/test_outputs.py" "$TASK_DIR/tests/test_outputs.py"

echo ">>> done: $TASK_DIR"
