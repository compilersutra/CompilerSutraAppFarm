# hpc/saxpy@0.1.0

M1-09 dual-backend proof app: same identity, `cpu` and `hip` targets.

```bash
csfarm plan hpc/saxpy@0.1.0 --flags baseline --backend cpu
csfarm run  hpc/saxpy@0.1.0 --flags baseline --backend cpu --skip-perf

csfarm plan hpc/saxpy@0.1.0 --flags baseline --backend hip
csfarm run  hpc/saxpy@0.1.0 --flags baseline --backend hip --skip-perf
# → PASSED on real HIP device, or UNAVAILABLE (never silent CPU fallback)
```

Correctness: `--check` compares device output to CPU reference (abs tol 1e-4).

HIP notes (ROCm 7 / clang 20 on this lab):
- Offload arch: `gfx1200` (RX 9060 XT)
- Build uses `hipcc` + `saxpy_hip.cpp` with `-x hip` (not `enable_language(HIP)`; `.hip` made CMake auto-enable HIP and fail empty `HIP_ARCHITECTURES`)
- `saxpy_hip.cpp` defines `__CLANG_CUDA_COMPLEX_BUILTINS` to dodge a ROCm header bug (`max` vs `fmax`)
