cmake_minimum_required(VERSION 3.20)
project(project_name CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include(FetchContent)
FetchContent_Declare(
  googletest
  URL https://github.com/google/googletest/archive/refs/tags/v1.14.0.zip
)
FetchContent_MakeAvailable(googletest)

add_library(example src/example.cpp)
target_include_directories(example PUBLIC include)

enable_testing()
add_executable(test_example tests/test_example.cpp)
target_link_libraries(test_example example GTest::gtest_main)
include(GoogleTest)
gtest_discover_tests(test_example)
