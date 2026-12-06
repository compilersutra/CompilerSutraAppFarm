// ROCm 7 / clang 20: amd_hip_runtime.h includes __clang_cuda_complex_builtins.h
// before cuda_wrappers/algorithm, so device ::max is missing. Skip that header.
#define __CLANG_CUDA_COMPLEX_BUILTINS

#include <hip/hip_runtime.h>

#include "saxpy.hpp"

#include <chrono>
#include <stdexcept>
#include <string>

static inline bool hip_ok(hipError_t st, std::string* err, const char* what) {
  if (st == hipSuccess) {
    return true;
  }
  if (err) {
    *err = std::string(what) + ": " + hipGetErrorString(st);
  }
  return false;
}

bool hip_device_ok(std::string* err) {
  int count = 0;
  if (!hip_ok(hipGetDeviceCount(&count), err, "hipGetDeviceCount")) {
    return false;
  }
  if (count <= 0) {
    if (err) {
      *err = "no HIP devices";
    }
    return false;
  }
  return hip_ok(hipSetDevice(0), err, "hipSetDevice");
}

__global__ void saxpy_kernel(float a, const float* x, float* y, unsigned long long n) {
  const unsigned long long i =
      static_cast<unsigned long long>(blockIdx.x) * blockDim.x + threadIdx.x;
  if (i < n) {
    y[i] = a * x[i] + y[i];
  }
}

SaxpyResult saxpy_hip(float a, const std::vector<float>& x, std::vector<float>& y) {
  SaxpyResult out;
  std::string err;
  if (!hip_device_ok(&err)) {
    throw std::runtime_error(err);
  }
  const std::size_t n = x.size();
  float *dx = nullptr;
  float *dy = nullptr;
  if (!hip_ok(hipMalloc(reinterpret_cast<void**>(&dx), n * sizeof(float)), &err, "hipMalloc x") ||
      !hip_ok(hipMalloc(reinterpret_cast<void**>(&dy), n * sizeof(float)), &err, "hipMalloc y")) {
    throw std::runtime_error(err);
  }
  if (!hip_ok(hipMemcpy(dx, x.data(), n * sizeof(float), hipMemcpyHostToDevice), &err, "H2D x") ||
      !hip_ok(hipMemcpy(dy, y.data(), n * sizeof(float), hipMemcpyHostToDevice), &err, "H2D y")) {
    (void)hipFree(dx);
    (void)hipFree(dy);
    throw std::runtime_error(err);
  }

  const int block = 256;
  const int grid = static_cast<int>(
      (n + static_cast<std::size_t>(block) - 1) / static_cast<std::size_t>(block));
  const auto t0 = std::chrono::steady_clock::now();
  hipLaunchKernelGGL(
      saxpy_kernel,
      dim3(grid),
      dim3(block),
      0,
      0,
      a,
      dx,
      dy,
      static_cast<unsigned long long>(n));
  if (!hip_ok(hipDeviceSynchronize(), &err, "hipDeviceSynchronize")) {
    (void)hipFree(dx);
    (void)hipFree(dy);
    throw std::runtime_error(err);
  }
  const auto t1 = std::chrono::steady_clock::now();

  if (!hip_ok(hipMemcpy(y.data(), dy, n * sizeof(float), hipMemcpyDeviceToHost), &err, "D2H y")) {
    (void)hipFree(dx);
    (void)hipFree(dy);
    throw std::runtime_error(err);
  }
  (void)hipFree(dx);
  (void)hipFree(dy);

  double sum = 0.0;
  for (float v : y) {
    sum += static_cast<double>(v);
  }
  out.checksum = sum;
  out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
  return out;
}
