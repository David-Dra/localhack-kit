# Hand Picked public benchmark, RTX 5070 Ti

ROWS: 10 public fictional decisions
MODEL_A: Qwen3.5-0.8B-GGUF
A_RAW: 20.0%
A_HARNESS: 50.0%
A_SPEED: 0.06 s per item
A_RAM: 0.711 GB estimated weight size
MODEL_B: Qwen3.5-2B-GGUF
B_RAW: 40.0%
B_HARNESS: 80.0%
B_SPEED: 0.08 s per item
B_RAM: 1.870 GB estimated weight size
HARNESS_PARTS: sorting rules, 10 examples, JSON schema, validation and one retry when needed
VERDICT: Qwen3.5-2B-GGUF selected on this public sample, 1.47 GB less RAM than Qwen3.5-4B

11 December 2026. Windows 11 desktop, NVIDIA GeForce RTX 5070 Ti (16 GB VRAM), Lemonade llama.cpp CUDA backend.
Lemonade reported GPU for all three models; schema status enforced for all.
Third candidate Qwen3.5-4B-GGUF (3.34 GB): raw 40.0%, harness 80.0%, 0.14 s per item.
Wi-Fi was on. The scorer used the local Lemonade endpoint only.
The same rows on this machine's CPU (llama.cpp CPU backend) also picked Qwen3.5-2B: harness 90.0%, 0.75 s per item.
With 10 rows, one row is 10 points, so differences of 10 points between runs are noise.
The 48-row private comparison is pending.

[Raw run](samples/rtx5070ti_run.json)
