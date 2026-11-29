#include "saxpy.hpp"

#include <chrono>

SaxpyResult saxpy_cpu(float a, const std::vector<float>& x, std::vector<float>& y) {
  const auto t0 = std::chrono::steady_clock::now();
  const std::size_t n = x.size();
  for (std::size_t i = 0; i < n; ++i) {
    y[i] = a * x[i] + y[i];
  }
  const auto t1 = std::chrono::steady_clock::now();
  double sum = 0.0;
  for (float v : y) {
    sum += static_cast<double>(v);
  }
  SaxpyResult out;
  out.checksum = sum;
  out.elapsed_ms =
      std::chrono::duration<double, std::milli>(t1 - t0).count();
  return out;
}
