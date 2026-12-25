#!/bin/bash
# Runs on the Colab machine. bench/colab.py starts it with
#   COMMIT ORT_VERSION bench RUNS [ARGS...]   or   COMMIT ORT_VERSION index NAME FOLDER_NAME
# A file gets its final name in out/ only when it is complete, because the Mac fetches what it sees.
# No `||` after a function call: bash would then ignore failures inside the function.
set -euo pipefail
commit=$1 ort=$2 mode=$3 what=$4
shift 4
cd /content
mkdir -p out spy parts
lap() { echo "## $1: $SECONDS s"; SECONDS=0; }

cat course.tgz.* >course.tgz
sha256sum --quiet -c course.sha256
pip install -q uv
git clone -q https://github.com/paulhondola/groundly g
cd g
git checkout -q "$commit"
uv sync --locked --no-dev -q
# `uv run` would put the CPU package back, so nothing below uses it.
uv pip uninstall -q --python .venv/bin/python onnxruntime
uv pip install -q --python .venv/bin/python "onnxruntime-gpu==$ort"
.venv/bin/python - <<'PY'
import sys

import onnxruntime
import torch

if not torch.cuda.is_available():
    sys.exit("PyTorch sees no GPU")
if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
    sys.exit("ONNX Runtime has no CUDA provider, so OCR would run on the CPU")
PY
export PATH=$PWD/.venv/bin:$PATH
lap install

# Writes down the providers of every model the extraction worker opens, and again when ONNX Runtime
# moves one to the CPU because the GPU failed, which it does without an error. The first line shows
# that the worker was watched, so an empty record can't pass for "no OCR".
cat >/content/spy/sitecustomize.py <<'PY'
import json
import os
import sys

if "groundly_rag.extraction.extract_worker" in sys.orig_argv and os.environ.get("OCR_RECORD"):
    import onnxruntime

    def record(value):
        with open(os.environ["OCR_RECORD"], "a") as file:
            file.write(json.dumps(value) + "\n")

    create = onnxruntime.InferenceSession._create_inference_session

    def recorded(self, *args, **kwargs):
        create(self, *args, **kwargs)
        record(self.get_providers())

    onnxruntime.InferenceSession._create_inference_session = recorded
    record("worker")
PY

measured() { # FOLDER COMMAND...
    local to=$1
    shift
    mkdir -p "$to"
    nvidia-smi --query-gpu=name,driver_version --format=csv,noheader >"$to/gpu.txt"
    lscpu | sed -n 's/^Model name: *//p' >"$to/cpu.txt"
    nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -lms 500 >"$to/memory.txt" &
    local watch=$!
    (
        export PYTHONPATH=/content/spy OCR_RECORD=$to/ocr.txt
        "$@"
    )
    kill "$watch"
    wait "$watch" || true # it must have stopped writing before its file is packed
}

hand_over() { # FOLDER
    tar -czf /content/parts/run.tgz -C "$1" .
    mv /content/parts/run.tgz "/content/out/$(basename "$1").tgz"
}

index_course() { # NAME FOLDER
    export GROUNDLY_HOME=/content/home
    mkdir -p "$GROUNDLY_HOME"
    groundly start
    groundly models install
    SECONDS=0
    # index exits 1 for one failed file too. The course is still worth having, so only a job
    # that didn't succeed ends the run.
    groundly index "$1" "$2" --copy | tee /content/index.log || true
    grep -q '^job [0-9]* succeeded' /content/index.log
    lap index
    groundly export "$1" --to /content/bundle -y
    groundly stop
}

if [ "$mode" = bench ]; then
    mkdir -p bench/reference
    tar -xzf /content/course.tgz -C bench/reference
    for n in $(seq "$what"); do
        run=/content/run-$n
        measured "$run" python -m bench.retrieval.run \
            --label "colab-t4-${commit:0:8}-r$n" "$@"
        mkdir "$run/results"
        mv bench/results/*.json "$run/results/"
        hand_over "$run"
        lap "run $n"
    done
else
    mkdir /content/in
    tar -xzf /content/course.tgz -C /content/in
    # The folder keeps its own name: the source is named after it, and citations carry that name.
    measured /content/run-1 index_course "$what" "/content/in/$1"
    (cd /content && sha256sum bundle) >/content/run-1/bundle.sha256
    split -b 32M -d -a 3 /content/bundle /content/parts/bundle.
    mv /content/parts/bundle.* /content/out/
    hand_over /content/run-1
fi
