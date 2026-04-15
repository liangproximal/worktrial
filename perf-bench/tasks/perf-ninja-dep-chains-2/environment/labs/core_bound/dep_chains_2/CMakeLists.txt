cmake_minimum_required(VERSION 2.8.12)

project(lab)

# Disable SLP vectorization to isolate the effect of breaking a dependency chain.
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -fno-tree-slp-vectorize")

macro(remove_cxx_flag flag)
  string(REPLACE "${flag}" "" CMAKE_CXX_FLAGS_RELEASE "${CMAKE_CXX_FLAGS_RELEASE}")
endmacro()

# Clear the -O3 flag in the CMAKE_CXX_FLAGS_RELEASE, otherwise it will reenable SLP vectorization.
remove_cxx_flag("-O3")

include(/app/tools/labs.cmake)
