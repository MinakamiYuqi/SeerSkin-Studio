cmake_minimum_required(VERSION 3.22.1)
project(seerskin_native LANGUAGES C CXX)

file(GLOB ASTCENC_SRCS "${CMAKE_CURRENT_SOURCE_DIR}/third_party/astcenc/*.cpp")

add_library(seerskin_native SHARED
    seerskin_jni.cpp
    third_party/lz4/lz4.c
    third_party/lz4/lz4hc.c
    ${ASTCENC_SRCS}
)

target_include_directories(seerskin_native PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/third_party/lz4
    ${CMAKE_CURRENT_SOURCE_DIR}/third_party/astcenc
)

# Configure ARM astcenc SIMD flags cleanly per Android ABI
if(ANDROID_ABI STREQUAL "arm64-v8a")
    target_compile_definitions(seerskin_native PRIVATE
        ASTCENC_NEON=1
        ASTCENC_SSE=0
        ASTCENC_AVX=0
        ASTCENC_POPCNT=0
        ASTCENC_F16C=0
    )
elseif(ANDROID_ABI STREQUAL "x86_64")
    target_compile_definitions(seerskin_native PRIVATE
        ASTCENC_NEON=0
        ASTCENC_SSE=41
        ASTCENC_AVX=0
        ASTCENC_POPCNT=1
        ASTCENC_F16C=0
    )
    target_compile_options(seerskin_native PRIVATE -msse4.1 -mpopcnt)
else()
    target_compile_definitions(seerskin_native PRIVATE
        ASTCENC_NEON=0
        ASTCENC_SSE=0
        ASTCENC_AVX=0
        ASTCENC_POPCNT=0
        ASTCENC_F16C=0
    )
endif()

find_library(log-lib log)
find_library(jnigraphics-lib jnigraphics)
target_link_libraries(seerskin_native ${log-lib} ${jnigraphics-lib})
