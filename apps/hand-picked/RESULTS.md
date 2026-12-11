# Hand Picked public benchmark

ROWS: 10 public fictional decisions
MODEL_A: Qwen3-0.6B-GGUF
A_RAW: 0.0%
A_HARNESS: 50.0%
A_SPEED: 1.58 s per item
A_RAM: 0.356 GB estimated weight size
MODEL_B: Qwen3.5-2B-GGUF
B_RAW: 40.0%
B_HARNESS: 90.0%
B_SPEED: 3.42 s per item
B_RAM: 1.870 GB estimated weight size
HARNESS_PARTS: sorting rules, 10 examples, JSON schema, validation and one retry when needed
VERDICT: Qwen3.5-2B-GGUF selected on this public sample

11 December 2026. Linux demo PC, NVIDIA GeForce GTX 1650 with Max-Q Design (4 GiB VRAM).
Lemonade reported GPU for both harness runs and schema status enforced / enforced.
Wi-Fi state was not recorded. The scorer used the local Lemonade endpoint.
The 48-row private comparison and a Ryzen AI run are pending.
A second GPU run on an RTX 5070 Ti picked the same model: [RESULTS-rtx5070ti.md](RESULTS-rtx5070ti.md).

[Replay data](samples/public_run.json)
