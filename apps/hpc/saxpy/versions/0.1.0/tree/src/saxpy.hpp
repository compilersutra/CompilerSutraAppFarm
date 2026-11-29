#pragma once

#include <cstddef>
#include <string>
#include <vector>

struct SaxpyResult {
  double checksum = 0.0;
  double elapsed_ms = 0.0;
};

SaxpyResult saxpy_cpu(float a, const std::vector<float>& x, std::vector<float>& y);

#if defined(CSFARM_HAS_HIP)
SaxpyResult saxpy_hip(float a, const std::vector<float>& x, std::vector<float>& y);
bool hip_device_ok(std::string* err);
#endif
