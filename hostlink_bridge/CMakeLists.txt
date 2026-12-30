cmake_minimum_required(VERSION 3.20)
project(HostLinkBridge CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable(HostLinkBridge src/main.cpp)
target_link_libraries(HostLinkBridge PRIVATE ws2_32)

if(MSVC)
    target_compile_options(HostLinkBridge PRIVATE /W4)
endif()
