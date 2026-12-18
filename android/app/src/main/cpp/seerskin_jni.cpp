#include <jni.h>
#include <android/log.h>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <memory>
#include <thread>
#include <vector>

#include "lz4.h"
#include "lz4hc.h"
#include "astcenc.h"

#define LOG_TAG "SeerSkinNative"
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)

static void throwRuntime(JNIEnv* env, const char* msg) {
    jclass cls = env->FindClass("java/lang/RuntimeException");
    if (cls) {
        env->ThrowNew(cls, msg);
    }
}

static void flipVerticalRGBA(uint8_t* buf, int width, int height) {
    const size_t rowBytes = static_cast<size_t>(width) * 4;
    std::vector<uint8_t> tmp(rowBytes);
    for (int y = 0; y < height / 2; ++y) {
        uint8_t* top = buf + static_cast<size_t>(y) * rowBytes;
        uint8_t* bot = buf + static_cast<size_t>(height - 1 - y) * rowBytes;
        std::memcpy(tmp.data(), top, rowBytes);
        std::memcpy(top, bot, rowBytes);
        std::memcpy(bot, tmp.data(), rowBytes);
    }
}

extern "C" {

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_lz4Decompress(
    JNIEnv* env, jclass, jbyteArray srcArr, jint uncompressedSize) {
    if (!srcArr || uncompressedSize < 0) {
        throwRuntime(env, "Invalid LZ4 decompress arguments");
        return nullptr;
    }
    jsize srcLen = env->GetArrayLength(srcArr);
    std::vector<char> src(static_cast<size_t>(srcLen));
    env->GetByteArrayRegion(srcArr, 0, srcLen, reinterpret_cast<jbyte*>(src.data()));

    std::vector<char> dst(static_cast<size_t>(uncompressedSize));
    int decoded = LZ4_decompress_safe(src.data(), dst.data(), srcLen, uncompressedSize);
    if (decoded < 0) {
        LOGE("LZ4_decompress_safe failed: %d (src=%d, expected=%d)", decoded, srcLen, uncompressedSize);
        throwRuntime(env, "LZ4 decompression failed");
        return nullptr;
    }

    jbyteArray out = env->NewByteArray(decoded);
    if (!out) return nullptr;
    env->SetByteArrayRegion(out, 0, decoded, reinterpret_cast<const jbyte*>(dst.data()));
    return out;
}

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_lz4Compress(
    JNIEnv* env, jclass, jbyteArray srcArr) {
    if (!srcArr) {
        throwRuntime(env, "Invalid LZ4 compress arguments");
        return nullptr;
    }
    jsize srcLen = env->GetArrayLength(srcArr);
    std::vector<char> src(static_cast<size_t>(srcLen));
    env->GetByteArrayRegion(srcArr, 0, srcLen, reinterpret_cast<jbyte*>(src.data()));

    int maxDst = LZ4_compressBound(srcLen);
    std::vector<char> dst(static_cast<size_t>(maxDst));
    int compLen = LZ4_compress_default(src.data(), dst.data(), srcLen, maxDst);
    if (compLen <= 0) {
        throwRuntime(env, "LZ4 compression failed");
        return nullptr;
    }

    jbyteArray out = env->NewByteArray(compLen);
    if (!out) return nullptr;
    env->SetByteArrayRegion(out, 0, compLen, reinterpret_cast<const jbyte*>(dst.data()));
    return out;
}

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_astcDecode(
    JNIEnv* env, jclass, jbyteArray astcArr, jint width, jint height,
    jint blockW, jint blockH, jboolean flipVertical) {
    if (!astcArr || width <= 0 || height <= 0 || blockW < 4 || blockH < 4) {
        throwRuntime(env, "Invalid ASTC decode arguments");
        return nullptr;
    }
    jsize compLen = env->GetArrayLength(astcArr);
    std::vector<uint8_t> comp(static_cast<size_t>(compLen));
    env->GetByteArrayRegion(astcArr, 0, compLen, reinterpret_cast<jbyte*>(comp.data()));

    astcenc_config config {};
    astcenc_error st = astcenc_config_init(
        ASTCENC_PRF_LDR,
        static_cast<unsigned int>(blockW),
        static_cast<unsigned int>(blockH),
        1,
        ASTCENC_PRE_FAST,
        ASTCENC_FLG_DECOMPRESS_ONLY,
        &config
    );
    if (st != ASTCENC_SUCCESS) {
        LOGE("astcenc_config_init failed: %s", astcenc_get_error_string(st));
        throwRuntime(env, astcenc_get_error_string(st));
        return nullptr;
    }

    unsigned int threadCount = std::max(1u, std::min(4u, std::thread::hardware_concurrency()));
    astcenc_context* ctx = nullptr;
    st = astcenc_context_alloc(&config, threadCount, &ctx);
    if (st != ASTCENC_SUCCESS || !ctx) {
        LOGE("astcenc_context_alloc failed: %s", astcenc_get_error_string(st));
        throwRuntime(env, astcenc_get_error_string(st));
        return nullptr;
    }

    const size_t rgbaSize = static_cast<size_t>(width) * static_cast<size_t>(height) * 4;
    std::vector<uint8_t> rgba(rgbaSize);
    void* slices[1] = { rgba.data() };
    astcenc_image img {};
    img.dim_x = static_cast<unsigned int>(width);
    img.dim_y = static_cast<unsigned int>(height);
    img.dim_z = 1;
    img.data_type = ASTCENC_TYPE_U8;
    img.data = slices;

    const astcenc_swizzle swz { ASTCENC_SWZ_R, ASTCENC_SWZ_G, ASTCENC_SWZ_B, ASTCENC_SWZ_A };

    std::vector<std::thread> workers;
    std::vector<astcenc_error> errs(threadCount, ASTCENC_SUCCESS);
    for (unsigned int t = 0; t < threadCount; ++t) {
        workers.emplace_back([&, t]() {
            errs[t] = astcenc_decompress_image(ctx, comp.data(), comp.size(), &img, &swz, t);
        });
    }
    for (auto& w : workers) w.join();
    astcenc_context_free(ctx);

    for (auto e : errs) {
        if (e != ASTCENC_SUCCESS) {
            LOGE("astcenc_decompress_image failed: %s", astcenc_get_error_string(e));
            throwRuntime(env, astcenc_get_error_string(e));
            return nullptr;
        }
    }

    if (flipVertical) {
        flipVerticalRGBA(rgba.data(), width, height);
    }

    jbyteArray out = env->NewByteArray(static_cast<jsize>(rgbaSize));
    if (!out) return nullptr;
    env->SetByteArrayRegion(out, 0, static_cast<jsize>(rgbaSize), reinterpret_cast<const jbyte*>(rgba.data()));
    return out;
}

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_astcEncode(
    JNIEnv* env, jclass, jbyteArray rgbaArr, jint width, jint height,
    jint blockW, jint blockH, jfloat quality, jboolean flipVertical) {
    if (!rgbaArr || width <= 0 || height <= 0 || blockW < 4 || blockH < 4) {
        throwRuntime(env, "Invalid ASTC encode arguments");
        return nullptr;
    }
    const size_t expectedSize = static_cast<size_t>(width) * static_cast<size_t>(height) * 4;
    if (static_cast<size_t>(env->GetArrayLength(rgbaArr)) < expectedSize) {
        throwRuntime(env, "RGBA buffer too small for ASTC encode");
        return nullptr;
    }

    std::vector<uint8_t> rgba(expectedSize);
    env->GetByteArrayRegion(rgbaArr, 0, static_cast<jsize>(expectedSize), reinterpret_cast<jbyte*>(rgba.data()));
    if (flipVertical) {
        flipVerticalRGBA(rgba.data(), width, height);
    }

    astcenc_config config {};
    astcenc_error st = astcenc_config_init(
        ASTCENC_PRF_LDR,
        static_cast<unsigned int>(blockW),
        static_cast<unsigned int>(blockH),
        1,
        quality,
        0,
        &config
    );
    if (st != ASTCENC_SUCCESS) {
        LOGE("astcenc_config_init(enc) failed: %s", astcenc_get_error_string(st));
        throwRuntime(env, astcenc_get_error_string(st));
        return nullptr;
    }

    unsigned int threadCount = std::max(1u, std::min(6u, std::thread::hardware_concurrency()));
    astcenc_context* ctx = nullptr;
    st = astcenc_context_alloc(&config, threadCount, &ctx);
    if (st != ASTCENC_SUCCESS || !ctx) {
        LOGE("astcenc_context_alloc(enc) failed: %s", astcenc_get_error_string(st));
        throwRuntime(env, astcenc_get_error_string(st));
        return nullptr;
    }

    const size_t blocksX = (static_cast<size_t>(width) + blockW - 1) / blockW;
    const size_t blocksY = (static_cast<size_t>(height) + blockH - 1) / blockH;
    const size_t outSize = blocksX * blocksY * 16;
    std::vector<uint8_t> comp(outSize);

    void* slices[1] = { rgba.data() };
    astcenc_image img {};
    img.dim_x = static_cast<unsigned int>(width);
    img.dim_y = static_cast<unsigned int>(height);
    img.dim_z = 1;
    img.data_type = ASTCENC_TYPE_U8;
    img.data = slices;

    const astcenc_swizzle swz { ASTCENC_SWZ_R, ASTCENC_SWZ_G, ASTCENC_SWZ_B, ASTCENC_SWZ_A };

    std::vector<std::thread> workers;
    std::vector<astcenc_error> errs(threadCount, ASTCENC_SUCCESS);
    for (unsigned int t = 0; t < threadCount; ++t) {
        workers.emplace_back([&, t]() {
            errs[t] = astcenc_compress_image(ctx, &img, &swz, comp.data(), comp.size(), t);
        });
    }
    for (auto& w : workers) w.join();
    astcenc_context_free(ctx);

    for (auto e : errs) {
        if (e != ASTCENC_SUCCESS) {
            LOGE("astcenc_compress_image failed: %s", astcenc_get_error_string(e));
            throwRuntime(env, astcenc_get_error_string(e));
            return nullptr;
        }
    }

    jbyteArray out = env->NewByteArray(static_cast<jsize>(outSize));
    if (!out) return nullptr;
    env->SetByteArrayRegion(out, 0, static_cast<jsize>(outSize), reinterpret_cast<const jbyte*>(comp.data()));
    return out;
}

} // extern "C"
