# Run the benchmark and index a course on a Colab GPU

Date: 2026-12-25 · Status: design, approved by Paul on 2026-12-25 · Size: a small change, one PR

## Why

The thesis will report CUDA runs, and Paul has no NVIDIA machine. On 2026-12-24 the runs were done by hand on Colab. That worked, but one run silently did OCR on the CPU, and nothing recorded which machine and commit a number came from. A script makes a run repeatable, and rents the machine only while it works.

Groundly itself now uses the GPU ([design](2026-12-24-cuda-tuning-design.md)), so the script runs unedited product code.

## What it looks like

```text
$ python -m bench.colab bench --runs 3
Commit f058fed2, Tesla T4, 3 runs.
This sends 200 files (18 MB) from bench/reference/apd-materials to a Google Colab machine.
Every file in the folder is sent. The machine is deleted at the end.
Send them? [y/N] y
Machine groundly-bench-0412 is running. If this computer dies: colab stop -s groundly-bench-0412
install 108 s · run 1 · run 2 · run 3 · machine stopped

Run   index s   p50 ms   hit_exact@8   GPU peak MiB   OCR
1     …         …        …             …              3 of 3 sessions on CUDA
Results: bench/results/…-colab-t4-f058fed2-r1.json, …-r2.json, …-r3.json

$ python -m bench.colab index ~/courses/os --name os
…
Course: bench/results/os.groundly
Import it with: groundly import bench/results/os.groundly
```

## Goals

- `bench` runs the existing `bench.retrieval.run` on a Colab GPU, `--runs` times on one machine, and brings back its result files.
- `index` indexes a folder there and brings back a bundle that `groundly import` takes.
- Every result names its commit, GPU, driver, GPU memory peak, and where each OCR model ran.
- A run that fell back to the CPU fails instead of giving a number.
- The machine is stopped on success, on failure and on Ctrl-C.
- No course file leaves the computer before a yes to the question that names the folder.

## Non-goals

- A Groundly server on Colab, or RAG on Colab with Core on the Mac. Services stay private child processes of Core.
- Timing the untuned code. The GPU design has per-part times from before and after.
- A new benchmark, new metrics or a report. `thesis-results` (issue 114) owns the record.
- Granite and MinerU. `bench` passes any arguments after `--` on to `bench.retrieval.run`, so their cards can add an option there. `--phase-5a` is refused: its acceptance needs a memory reading that only macOS has.
- An import into Groundly. Paul runs it by hand, because replacing an existing course (`--replace`) deletes its questions and test history.
- Shipping this to students. It is development tooling in `bench/`.

**It fails even if it works when** a machine is left running unnoticed, a file is sent without a yes, or a CPU number is reported as a GPU one.

## Approaches

1. **A script that drives the `colab` command (chosen).** It is installed, signed in, and did every run so far. It adds no dependency.
2. **`colab run`.** One command that also releases the machine, but it takes one script and gives back only its output, so files would have to travel some other way.
3. **A notebook.** Easy to look at, and hard to repeat exactly.

## Design

Two files: `bench/colab.py` on the Mac, and a shell script beside it that it uploads and starts on the machine.

**Before renting**

- The commit is `HEAD`. The script refuses when a tracked file has uncommitted changes, or when GitHub doesn't have the commit, because the machine clones the public repository.
- `bench` checks the APD digest, as `bench.retrieval.run` does.
- `index` refuses Groundly's own folder, any folder inside it or around it, and a folder with a `progress.db` in it, because test history is never exported.
- It asks its question. There is no option to skip it, and no answer means no.

**On the machine**

1. Clone the commit, `uv sync --locked`, and swap in `onnxruntime-gpu` at the version in `uv.lock`, as the README describes.
2. Stop unless PyTorch sees CUDA and ONNX Runtime lists its CUDA provider.
3. Run the work in the background. The Mac follows its log, so a dropped connection doesn't end it.
4. A start-up hook, outside Groundly's code, writes down which provider each OCR model opened with, and any later move to the CPU: ONNX Runtime makes that move without an error when the GPU fails. `nvidia-smi` is sampled twice a second for the memory peak.

**Checking and saving**

- A run is refused if any OCR model opened without CUDA first or moved to the CPU. If no page needed OCR, the result says so.
- The script adds a `colab` block to each result file: commit, GPU, driver, processor, memory peak and OCR providers. The rest of the file is as `bench.retrieval.run` wrote it.
- `index` compares the bundle's SHA-256 on both sides. If single files failed, the bundle still comes back, the files are named and the script exits with an error.
- If a run fails, its log is saved in `bench/results/` and the script exits with an error. Runs that finished before it are kept.

**Stopping.** The machine is stopped in a `finally`, and the script then checks that `colab sessions` no longer lists it. If the Mac loses power or the script is killed, nothing can stop it from here, so the stop command is printed as soon as the machine exists. The job has a limit of 3 hours. Sending and fetching files come on top, with a limit for each part.

## Effects to know about

- **Course files go to Google.** `bench` needs the real APD course, because its labelled questions belong to those files. Approving this design doesn't approve sending it. The question is asked at every run.
- **Results contain course file names, and a bundle contains the course.** Both stay in `bench/results/`, which git ignores. `colab` also keeps what the machine printed, with the file names, in `~/.config/colab-cli/history/`.
- **Mac and Colab times are two computers.** They aren't a comparison of MLX with CUDA. Hit rates can be compared. RAM can't: macOS and Linux count it differently.
- **Colab machines vary.** All runs of one command share a machine. Runs from different days may not be the same hardware, which is why the processor is recorded.
- **The first run is slower.** Report it apart from the later ones.
- **Cost:** all of 2026-12-24's runs used about 1.3 compute units, and 473.68 are left.

## Done when

1. Tests with a fake `colab` command, which records what it is sent, show that nothing is uploaded and no machine is rented without a yes.
2. The same tests show that the machine is stopped after success, a failed run, a failed download and Ctrl-C.
3. Tests show the refusals: uncommitted changes, a commit GitHub doesn't have, a wrong digest, Groundly's own folder, and an OCR model on the CPU.
4. On a real T4, `index` on the synthetic course gives a bundle that imports into a temporary home on the Mac and answers a search.
5. On a real T4 with the CPU ONNX Runtime left in place on purpose, the script stops before indexing.
6. After items 4 and 5, `colab sessions` lists nothing.
7. After Paul's yes to sending APD, `bench --runs 3` gives three result files. If `hit_exact@8` or `hit_within1@8` is below the Mac's 0.94 or 0.98, the PR explains which questions changed.

Items 4 to 7 are run by hand. If Paul says no to item 7, `bench` ships tested only with the fake, and the PR says so.

## Left to the builder

- Whether `colab upload` takes a folder of several hundred MB. The largest file sent so far was 3 MB. If it doesn't, send it in parts.
- `bench.retrieval.run` has only been used on a Mac. Its unit tests run on Linux, but a whole run there may need a small fix.
- The table's exact columns.
