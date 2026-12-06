cmake_minimum_required(VERSION 3.18)
project(csfarm_saxpy LANGUAGES CXX)

# Stamp so build logs prove which tree was used (M1-09 hipcc path).
message(STATUS "csfarm saxpy tree: hipcc-x-hip (no enable_language HIP)")

option(ENABLE_HIP "Build HIP device path" OFF)
set(CSFARM_HIP_ARCH "gfx1200" CACHE STRING "AMD GPU offload arch for HIP")

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(saxpy
  src/main.cpp
  src/saxpy_cpu.cpp
)
target_include_directories(saxpy PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)

if(ENABLE_HIP)
  # Use .cpp + -x hip so CMake does not auto-enable the HIP language
  # (which failed with empty HIP_ARCHITECTURES on this ROCm 7 lab).
  target_sources(saxpy PRIVATE src/saxpy_hip.cpp)
  set_source_files_properties(src/saxpy_hip.cpp PROPERTIES
    COMPILE_OPTIONS "-x;hip;--offload-arch=${CSFARM_HIP_ARCH}"
  )
  target_compile_definitions(saxpy PRIVATE CSFARM_HAS_HIP=1)
  message(STATUS "csfarm saxpy HIP arch: ${CSFARM_HIP_ARCH}")
  find_path(HIP_INCLUDE_DIR hip/hip_runtime.h
    HINTS ENV ROCM_PATH /opt/rocm /opt/rocm-7.0.2
    PATH_SUFFIXES include)
  if(HIP_INCLUDE_DIR)
    target_include_directories(saxpy PRIVATE ${HIP_INCLUDE_DIR})
  endif()
endif()
