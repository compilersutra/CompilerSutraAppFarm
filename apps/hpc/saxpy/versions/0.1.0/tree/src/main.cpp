#include "saxpy.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

namespace {

void usage(const char* argv0) {
  std::cerr << "usage: " << argv0
            << " --device cpu|hip [--n N] [--alpha A] [--check] [--iters K]\n";
}

}  // namespace

int main(int argc, char** argv) {
  std::string device = "cpu";
  std::size_t n = 4096;
  float alpha = 2.0f;
  bool check = false;
  int iters = 1;

  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    auto need = [&](const char* flag) -> std::string {
      if (i + 1 >= argc) {
        std::cerr << "missing value for " << flag << "\n";
        std::exit(2);
      }
      return argv[++i];
    };
    if (arg == "--device") {
      device = need("--device");
    } else if (arg == "--n") {
      n = static_cast<std::size_t>(std::stoull(need("--n")));
    } else if (arg == "--alpha") {
      alpha = std::stof(need("--alpha"));
    } else if (arg == "--check") {
      check = true;
    } else if (arg == "--iters") {
      iters = std::stoi(need("--iters"));
    } else if (arg == "--help" || arg == "-h") {
      usage(argv[0]);
      return 0;
    } else {
      std::cerr << "unknown arg: " << arg << "\n";
      usage(argv[0]);
      return 2;
    }
  }

  if (device != "cpu" && device != "hip") {
    std::cerr << "device must be cpu or hip\n";
    return 2;
  }

  std::vector<float> x(n), y(n), y_ref(n);
  for (std::size_t i = 0; i < n; ++i) {
    x[i] = static_cast<float>((i % 97) + 1) * 0.01f;
    y[i] = static_cast<float>((i % 53) + 1) * 0.02f;
    y_ref[i] = y[i];
  }

  SaxpyResult result;
  try {
    if (device == "cpu") {
      for (int k = 0; k < iters; ++k) {
        y = y_ref;
        result = saxpy_cpu(alpha, x, y);
      }
    } else {
#if defined(CSFARM_HAS_HIP)
      std::string err;
      if (!hip_device_ok(&err)) {
        std::cerr << "HIP unavailable: " << err << "\n";
        return 3;
      }
      for (int k = 0; k < iters; ++k) {
        y = y_ref;
        result = saxpy_hip(alpha, x, y);
      }
#else
      std::cerr << "HIP path not compiled (build with -DENABLE_HIP=ON)\n";
      return 3;
#endif
    }
  } catch (const std::exception& ex) {
    std::cerr << "saxpy failed: " << ex.what() << "\n";
    return 1;
  }

  if (check) {
    auto expect = y_ref;
    saxpy_cpu(alpha, x, expect);
    double max_abs = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
      max_abs = std::max(max_abs, std::abs(static_cast<double>(y[i] - expect[i])));
    }
    constexpr double tol = 1e-4;
    if (max_abs > tol) {
      std::cerr << "check failed max_abs=" << max_abs << " tol=" << tol << "\n";
      return 1;
    }
    std::cout << "check ok max_abs=" << max_abs << "\n";
  }

  std::cout << "device=" << device << " n=" << n << " checksum=" << result.checksum
            << " elapsed_ms=" << result.elapsed_ms << "\n";
  return 0;
}
