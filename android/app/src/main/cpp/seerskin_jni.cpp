#include <jni.h>
#include <android/bitmap.h>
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

static void downsampleRgbaBox(
    const uint8_t* src,
    int width,
    int height,
    int factor,
    std::vector<uint8_t>& dst,
    int outW,
    int outH
) {
    const int f2 = factor * factor;
    const size_t srcRow = static_cast<size_t>(width) * 4;
    const size_t dstRow = static_cast<size_t>(outW) * 4;
    dst.resize(static_cast<size_t>(outH) * dstRow);
    for (int oy = 0; oy < outH; ++oy) {
        const int syBase = oy * factor;
        for (int ox = 0; ox < outW; ++ox) {
            const int sxBase = ox * factor;
            uint32_t sumR = 0, sumG = 0, sumB = 0, sumA = 0;
            for (int dy = 0; dy < factor; ++dy) {
                const uint8_t* rowPtr = src + static_cast<size_t>(syBase + dy) * srcRow + static_cast<size_t>(sxBase) * 4;
                for (int dx = 0; dx < factor; ++dx) {
                    const uint8_t* p = rowPtr + dx * 4;
                    sumR += p[0];
                    sumG += p[1];
                    sumB += p[2];
                    sumA += p[3];
                }
            }
            uint8_t* outP = dst.data() + static_cast<size_t>(oy) * dstRow + static_cast<size_t>(ox) * 4;
            outP[0] = static_cast<uint8_t>((sumR + f2 / 2) / f2);
            outP[1] = static_cast<uint8_t>((sumG + f2 / 2) / f2);
            outP[2] = static_cast<uint8_t>((sumB + f2 / 2) / f2);
            outP[3] = static_cast<uint8_t>((sumA + f2 / 2) / f2);
        }
    }
}

static bool decodeAstcToVector(
    JNIEnv* env,
    jbyteArray astcArr,
    int width,
    int height,
    int blockW,
    int blockH,
    bool flipVertical,
    std::vector<uint8_t>& rgba
) {
    if (!astcArr || width <= 0 || height <= 0 || blockW < 4 || blockH < 4) {
        throwRuntime(env, "Invalid ASTC decode arguments");
        return false;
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
        return false;
    }

    unsigned int threadCount = std::max(1u, std::min(4u, std::thread::hardware_concurrency()));
    astcenc_context* ctx = nullptr;
    st = astcenc_context_alloc(&config, threadCount, &ctx);
    if (st != ASTCENC_SUCCESS || !ctx) {
        LOGE("astcenc_context_alloc failed: %s", astcenc_get_error_string(st));
        throwRuntime(env, astcenc_get_error_string(st));
        return false;
    }

    const size_t rgbaSize = static_cast<size_t>(width) * static_cast<size_t>(height) * 4;
    rgba.resize(rgbaSize);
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
            return false;
        }
    }

    if (flipVertical) {
        flipVerticalRGBA(rgba.data(), width, height);
    }
    return true;
}

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_astcDecode(
    JNIEnv* env, jclass, jbyteArray astcArr, jint width, jint height,
    jint blockW, jint blockH, jboolean flipVertical) {
    std::vector<uint8_t> rgba;
    if (!decodeAstcToVector(env, astcArr, width, height, blockW, blockH, flipVertical == JNI_TRUE, rgba)) {
        return nullptr;
    }

    jbyteArray out = env->NewByteArray(static_cast<jsize>(rgba.size()));
    if (!out) return nullptr;
    env->SetByteArrayRegion(out, 0, static_cast<jsize>(rgba.size()), reinterpret_cast<const jbyte*>(rgba.data()));
    return out;
}

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_astcDecodeDownsampled(
    JNIEnv* env, jclass, jbyteArray astcArr, jint width, jint height,
    jint blockW, jint blockH, jboolean flipVertical, jint downsampleFactor) {
    int factor = downsampleFactor <= 1 ? 1 : downsampleFactor;
    if (factor > 1 && (width < factor || height < factor || (width % factor) != 0 || (height % factor) != 0)) {
        factor = 1;
    }
    std::vector<uint8_t> rgba;
    if (!decodeAstcToVector(env, astcArr, width, height, blockW, blockH, flipVertical == JNI_TRUE, rgba)) {
        return nullptr;
    }
    if (factor <= 1) {
        jbyteArray out = env->NewByteArray(static_cast<jsize>(rgba.size()));
        if (!out) return nullptr;
        env->SetByteArrayRegion(out, 0, static_cast<jsize>(rgba.size()), reinterpret_cast<const jbyte*>(rgba.data()));
        return out;
    }

    const int outW = width / factor;
    const int outH = height / factor;
    std::vector<uint8_t> smallRgba;
    downsampleRgbaBox(rgba.data(), width, height, factor, smallRgba, outW, outH);
    std::vector<uint8_t>().swap(rgba);

    jbyteArray out = env->NewByteArray(static_cast<jsize>(smallRgba.size()));
    if (!out) return nullptr;
    env->SetByteArrayRegion(out, 0, static_cast<jsize>(smallRgba.size()), reinterpret_cast<const jbyte*>(smallRgba.data()));
    return out;
}

static jbyteArray compressRgbaNativeToAstc(
    JNIEnv* env,
    std::vector<uint8_t>& rgba,
    int width,
    int height,
    int blockW,
    int blockH,
    float quality
) {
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

    // Release 256MB native RGBA buffer immediately before allocating Java output ByteArray
    std::vector<uint8_t>().swap(rgba);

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
    return compressRgbaNativeToAstc(env, rgba, width, height, blockW, blockH, quality);
}

JNIEXPORT jbyteArray JNICALL
Java_com_minakami_seerskin_core_NativeCodec_astcEncodeBitmap(
    JNIEnv* env, jclass, jobject bitmap, jint blockW, jint blockH,
    jfloat quality, jboolean flipVertical, jboolean unpremultiplyAlpha) {
    if (!bitmap || blockW < 4 || blockH < 4) {
        throwRuntime(env, "Invalid ASTC bitmap encode arguments");
        return nullptr;
    }
    AndroidBitmapInfo info {};
    if (AndroidBitmap_getInfo(env, bitmap, &info) != ANDROID_BITMAP_RESULT_SUCCESS) {
        throwRuntime(env, "AndroidBitmap_getInfo failed");
        return nullptr;
    }
    if (info.format != ANDROID_BITMAP_FORMAT_RGBA_8888 || info.width == 0 || info.height == 0) {
        throwRuntime(env, "astcEncodeBitmap requires non-empty ARGB_8888 Bitmap");
        return nullptr;
    }
    void* pixels = nullptr;
    if (AndroidBitmap_lockPixels(env, bitmap, &pixels) != ANDROID_BITMAP_RESULT_SUCCESS || !pixels) {
        throwRuntime(env, "AndroidBitmap_lockPixels failed");
        return nullptr;
    }

    const int width = static_cast<int>(info.width);
    const int height = static_cast<int>(info.height);
    const size_t rowBytes = static_cast<size_t>(width) * 4;
    std::vector<uint8_t> rgba(static_cast<size_t>(height) * rowBytes);
    const uint8_t* srcBase = static_cast<const uint8_t*>(pixels);
    const bool doFlip = (flipVertical == JNI_TRUE);
    const bool doUnpremul = (unpremultiplyAlpha == JNI_TRUE);

    for (int y = 0; y < height; ++y) {
        const uint8_t* srcRow = srcBase + static_cast<size_t>(doFlip ? (height - 1 - y) : y) * info.stride;
        uint8_t* dstRow = rgba.data() + static_cast<size_t>(y) * rowBytes;
        if (!doUnpremul) {
            std::memcpy(dstRow, srcRow, rowBytes);
        } else {
            for (int x = 0; x < width; ++x) {
                const uint8_t* sp = srcRow + static_cast<size_t>(x) * 4;
                uint8_t* dp = dstRow + static_cast<size_t>(x) * 4;
                const uint32_t a = sp[3];
                if (a == 0) {
                    dp[0] = 0; dp[1] = 0; dp[2] = 0; dp[3] = 0;
                } else if (a == 255) {
                    dp[0] = sp[0]; dp[1] = sp[1]; dp[2] = sp[2]; dp[3] = 255;
                } else {
                    const uint32_t half = a >> 1;
                    uint32_t r = (static_cast<uint32_t>(sp[0]) * 255u + half) / a;
                    uint32_t g = (static_cast<uint32_t>(sp[1]) * 255u + half) / a;
                    uint32_t b = (static_cast<uint32_t>(sp[2]) * 255u + half) / a;
                    dp[0] = static_cast<uint8_t>(r > 255u ? 255u : r);
                    dp[1] = static_cast<uint8_t>(g > 255u ? 255u : g);
                    dp[2] = static_cast<uint8_t>(b > 255u ? 255u : b);
                    dp[3] = static_cast<uint8_t>(a);
                }
            }
        }
    }
    AndroidBitmap_unlockPixels(env, bitmap);

    return compressRgbaNativeToAstc(env, rgba, width, height, blockW, blockH, quality);
}

} // extern "C"
