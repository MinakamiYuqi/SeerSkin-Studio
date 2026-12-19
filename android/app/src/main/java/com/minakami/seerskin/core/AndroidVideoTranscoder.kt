package com.minakami.seerskin.core

import android.graphics.SurfaceTexture
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMuxer
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.EGLContext
import android.opengl.EGLDisplay
import android.opengl.EGLExt
import android.opengl.EGLSurface
import android.opengl.GLES11Ext
import android.opengl.GLES20
import android.opengl.Matrix
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.Surface
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.util.UUID
import kotlin.math.max
import kotlin.math.round
import kotlin.math.roundToInt
import kotlin.math.roundToLong

/**
 * Native Android MediaExtractor + MediaCodec + EGL Surface-to-Surface + MediaMuxer
 * frame-dropping speed transcoder.
 *
 * Solves the Android/emulator stutter & stalled VideoPlayer issue where lossless MP4
 * header speed-up forces 1080p@60/90/150fps H.264 Level 4.1 decoding (far above spec).
 * Re-encodes to fast-start 720p@30fps H.264 with no audio track and 1s keyframe interval.
 */
object AndroidVideoTranscoder {

    private const val MIME_AVC = "video/avc"
    private const val EGL_RECORDABLE_ANDROID = 0x3142

    data class TranscodedMp4(
        val bytes: ByteArray,
        val width: Int,
        val height: Int,
        val fps: Double,
        val frameCount: Int,
        val durationSec: Double,
    )

    fun transcodeSpeed(
        cacheDir: File,
        mp4Bytes: ByteArray,
        speed: Double,
        maxWidth: Int = 1280,
        targetFps: Int = 30,
        bitRate: Int = 3_000_000,
    ): TranscodedMp4 {
        require(speed > 0.0) { "非法的视频倍速: $speed" }
        val t0 = System.currentTimeMillis()
        cacheDir.mkdirs()
        val tag = UUID.randomUUID().toString().replace("-", "").take(10)
        val inFile = File(cacheDir, "trans_in_$tag.mp4")
        val outFile = File(cacheDir, "trans_out_$tag.mp4")

        var extractor: MediaExtractor? = null
        var decoder: MediaCodec? = null
        var encoder: MediaCodec? = null
        var muxer: MediaMuxer? = null
        var muxerStarted = false
        var eglState: EglSurfaceBridge? = null
        var decoderSurface: Surface? = null
        var inputSurface: Surface? = null
        var frameThread: HandlerThread? = null

        try {
            inFile.writeBytes(mp4Bytes)

            extractor = MediaExtractor().apply { setDataSource(inFile.absolutePath) }
            var videoTrackIdx = -1
            var srcFormat: MediaFormat? = null
            for (i in 0 until extractor.trackCount) {
                val fmt = extractor.getTrackFormat(i)
                val mime = fmt.getString(MediaFormat.KEY_MIME) ?: continue
                if (mime.startsWith("video/")) {
                    videoTrackIdx = i
                    srcFormat = fmt
                    break
                }
            }
            if (videoTrackIdx < 0 || srcFormat == null) {
                throw IllegalStateException("源 MP4 未找到视频轨道")
            }
            extractor.selectTrack(videoTrackIdx)

            var srcW = srcFormat.getInteger(MediaFormat.KEY_WIDTH)
            var srcH = srcFormat.getInteger(MediaFormat.KEY_HEIGHT)
            val rot = if (srcFormat.containsKey(MediaFormat.KEY_ROTATION)) {
                srcFormat.getInteger(MediaFormat.KEY_ROTATION)
            } else {
                0
            }
            if (rot == 90 || rot == 270) {
                val t = srcW; srcW = srcH; srcH = t
            }
            val scale = if (srcW > maxWidth) maxWidth.toDouble() / srcW.toDouble() else 1.0
            val outW = max(16, (((srcW * scale) / 16.0).roundToInt() * 16))
            val outH = max(16, (((srcH * scale) / 16.0).roundToInt() * 16))

            val encFormat = MediaFormat.createVideoFormat(MIME_AVC, outW, outH).apply {
                setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
                setInteger(MediaFormat.KEY_BIT_RATE, bitRate)
                setInteger(MediaFormat.KEY_FRAME_RATE, targetFps)
                setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
            }
            encoder = MediaCodec.createEncoderByType(MIME_AVC)
            encoder.configure(encFormat, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            inputSurface = encoder.createInputSurface()
            encoder.start()
            Log.i("SeerSkinTranscoder", "start ${srcW}x${srcH} -> ${outW}x${outH}@${targetFps}fps speed=$speed enc=${encoder.name}")

            frameThread = HandlerThread("SeerVideoFrameWait").apply { start() }
            val frameHandler = Handler(frameThread.looper)

            eglState = EglSurfaceBridge(inputSurface, outW, outH, frameHandler)
            decoderSurface = Surface(eglState.surfaceTexture)

            val srcMime = srcFormat.getString(MediaFormat.KEY_MIME)!!
            decoder = MediaCodec.createDecoderByType(srcMime)
            decoder.configure(srcFormat, decoderSurface, null, 0)
            decoder.start()

            val activeMuxer = MediaMuxer(outFile.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
            muxer = activeMuxer
            var muxTrackIdx = -1

            val decInfo = MediaCodec.BufferInfo()
            val encInfo = MediaCodec.BufferInfo()
            var inputDone = false
            var decodeDone = false
            var encodeDone = false
            var encodedFrames = 0
            var firstSrcPtsUs = -1L
            var lastOutPtsUs = -1L
            var lastMuxPtsUs = -1L
            var maxOutPtsUs = 0L
            val minStepUs = (1_000_000.0 / targetFps.toDouble() * 0.90).toLong()
            val deadlineNs = System.nanoTime() + 90_000_000_000L

            fun drainEncoder(endOfStream: Boolean) {
                if (endOfStream) {
                    encoder.signalEndOfInputStream()
                }
                val timeoutUs = if (endOfStream) 10_000L else 0L
                var emptySpins = 0
                while (true) {
                    val outIdx = encoder.dequeueOutputBuffer(encInfo, timeoutUs)
                    when {
                        outIdx == MediaCodec.INFO_TRY_AGAIN_LATER -> {
                            if (!endOfStream) break
                            emptySpins++
                            if (emptySpins > 150 || System.nanoTime() > deadlineNs) {
                                encodeDone = true
                                break
                            }
                        }
                        outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                            if (muxerStarted) {
                                throw IllegalStateException("MediaMuxer 轨道格式异常重复变更")
                            }
                            muxTrackIdx = activeMuxer.addTrack(encoder.outputFormat)
                            activeMuxer.start()
                            muxerStarted = true
                        }
                        outIdx >= 0 -> {
                            emptySpins = 0
                            val encodedData = encoder.getOutputBuffer(outIdx)
                            if (encodedData != null && encInfo.size > 0 && (encInfo.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                                if (!muxerStarted) {
                                    throw IllegalStateException("MediaMuxer 尚未启动即收到视频帧")
                                }
                                encodedData.position(encInfo.offset)
                                encodedData.limit(encInfo.offset + encInfo.size)
                                if (encInfo.presentationTimeUs <= lastMuxPtsUs) {
                                    encInfo.presentationTimeUs = lastMuxPtsUs + 1L
                                }
                                lastMuxPtsUs = encInfo.presentationTimeUs
                                activeMuxer.writeSampleData(muxTrackIdx, encodedData, encInfo)
                            }
                            val eos = (encInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0
                            encoder.releaseOutputBuffer(outIdx, false)
                            if (eos) {
                                encodeDone = true
                                break
                            }
                        }
                    }
                }
            }

            while (!decodeDone) {
                if (System.nanoTime() > deadlineNs) {
                    throw IllegalStateException("视频流畅重编码超时（已编码 $encodedFrames 帧）")
                }

                if (!inputDone) {
                    val inIdx = decoder.dequeueInputBuffer(10_000L)
                    if (inIdx >= 0) {
                        val inBuf = decoder.getInputBuffer(inIdx)!!
                        val sampleSize = extractor.readSampleData(inBuf, 0)
                        if (sampleSize < 0) {
                            decoder.queueInputBuffer(inIdx, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            val pts = extractor.sampleTime
                            decoder.queueInputBuffer(inIdx, 0, sampleSize, pts, 0)
                            extractor.advance()
                        }
                    }
                }

                val outIdx = decoder.dequeueOutputBuffer(decInfo, 10_000L)
                if (outIdx >= 0) {
                    val isEos = (decInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0
                    if (decInfo.size > 0 && firstSrcPtsUs < 0L) {
                        firstSrcPtsUs = decInfo.presentationTimeUs
                    }
                    val relSrcPtsUs = if (firstSrcPtsUs >= 0L) (decInfo.presentationTimeUs - firstSrcPtsUs).coerceAtLeast(0L) else 0L
                    val outPtsUs = (relSrcPtsUs.toDouble() / speed).roundToLong().coerceAtLeast(0L)
                    val shouldRender = decInfo.size > 0 && (lastOutPtsUs < 0L || (outPtsUs - lastOutPtsUs) >= minStepUs)
                    if (shouldRender) {
                        eglState.resetFrameLatch()
                        decoder.releaseOutputBuffer(outIdx, true)
                        eglState.awaitNewFrame(3_000L)
                        eglState.drawFrameAndSwap(outPtsUs * 1000L)
                        lastOutPtsUs = outPtsUs
                        if (outPtsUs > maxOutPtsUs) maxOutPtsUs = outPtsUs
                        encodedFrames++
                        drainEncoder(false)
                    } else {
                        decoder.releaseOutputBuffer(outIdx, false)
                    }
                    if (isEos) {
                        decodeDone = true
                    }
                }
            }

            if (!encodeDone) {
                drainEncoder(true)
            }

            if (encodedFrames < 5 || !muxerStarted) {
                throw IllegalStateException("转码输出帧数不足（$encodedFrames 帧）")
            }

            try {
                muxer.stop()
            } finally {
                muxer.release()
                muxer = null
                muxerStarted = false
            }

            val rawOut = outFile.readBytes()
            val fastOut = Mp4SpeedPatcher.fastStartMp4(rawOut)
            val frameUs = 1_000_000.0 / targetFps.toDouble()
            val rawDur = Mp4SpeedPatcher.readMvhdDurationSec(fastOut)
                ?: ((maxOutPtsUs.toDouble() + frameUs) / 1_000_000.0)
            val durSec = round(rawDur * 100.0) / 100.0
            Log.i("SeerSkinTranscoder", "done ${outW}x${outH} frames=$encodedFrames dur=${durSec}s bytes=${fastOut.size} cost=${System.currentTimeMillis() - t0}ms")

            return TranscodedMp4(
                bytes = fastOut,
                width = outW,
                height = outH,
                fps = targetFps.toDouble(),
                frameCount = encodedFrames,
                durationSec = durSec,
            )
        } finally {
            try { decoder?.stop() } catch (_: Throwable) {}
            try { decoder?.release() } catch (_: Throwable) {}
            try { encoder?.stop() } catch (_: Throwable) {}
            try { encoder?.release() } catch (_: Throwable) {}
            try {
                if (muxer != null) {
                    if (muxerStarted) {
                        try { muxer.stop() } catch (_: Throwable) {}
                    }
                    muxer.release()
                }
            } catch (_: Throwable) {}
            try { extractor?.release() } catch (_: Throwable) {}
            try { decoderSurface?.release() } catch (_: Throwable) {}
            try { eglState?.release() } catch (_: Throwable) {}
            try { inputSurface?.release() } catch (_: Throwable) {}
            try { frameThread?.quitSafely() } catch (_: Throwable) {}
            try { inFile.delete() } catch (_: Throwable) {}
            try { outFile.delete() } catch (_: Throwable) {}
        }
    }

    /**
     * Minimal EGL14 + GLES2 external-OES surface-to-surface bridge for zero-copy GPU/codec transcoding.
     */
    private class EglSurfaceBridge(
        outputSurface: Surface,
        private val width: Int,
        private val height: Int,
        callbackHandler: Handler,
    ) {
        private var eglDisplay: EGLDisplay = EGL14.EGL_NO_DISPLAY
        private var eglContext: EGLContext = EGL14.EGL_NO_CONTEXT
        private var eglSurface: EGLSurface = EGL14.EGL_NO_SURFACE
        private var oesTexId = 0
        private var program = 0
        private var aPosLoc = 0
        private var aTexLoc = 0
        private var uMvpLoc = 0
        private var uStLoc = 0
        private val mvpMatrix = FloatArray(16)
        private val stMatrix = FloatArray(16)

        private val frameLock = Object()
        private var frameAvailable = false

        val surfaceTexture: SurfaceTexture

        private val vertexBuf: FloatBuffer
        private val texBuf: FloatBuffer

        init {
            eglDisplay = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
            if (eglDisplay === EGL14.EGL_NO_DISPLAY) throw IllegalStateException("无法获取 EGL display")
            val version = IntArray(2)
            if (!EGL14.eglInitialize(eglDisplay, version, 0, version, 1)) {
                throw IllegalStateException("EGL 初始化失败")
            }

            val attribsWithRec = intArrayOf(
                EGL14.EGL_RED_SIZE, 8,
                EGL14.EGL_GREEN_SIZE, 8,
                EGL14.EGL_BLUE_SIZE, 8,
                EGL14.EGL_ALPHA_SIZE, 8,
                EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
                EGL_RECORDABLE_ANDROID, 1,
                EGL14.EGL_NONE,
            )
            val attribsFallback = intArrayOf(
                EGL14.EGL_RED_SIZE, 8,
                EGL14.EGL_GREEN_SIZE, 8,
                EGL14.EGL_BLUE_SIZE, 8,
                EGL14.EGL_ALPHA_SIZE, 8,
                EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
                EGL14.EGL_NONE,
            )
            val configs = arrayOfNulls<EGLConfig>(1)
            val numConfigs = IntArray(1)
            val picked = EGL14.eglChooseConfig(eglDisplay, attribsWithRec, 0, configs, 0, 1, numConfigs, 0) && numConfigs[0] > 0
            if (!picked) {
                Log.w("SeerSkinTranscoder", "EGL_RECORDABLE_ANDROID unavailable, falling back to standard ES2 config")
                if (!EGL14.eglChooseConfig(eglDisplay, attribsFallback, 0, configs, 0, 1, numConfigs, 0) || numConfigs[0] == 0) {
                    throw IllegalStateException("无法匹配可用的 EGL ES2 配置")
                }
            }
            val ctxAttribs = intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE)
            eglContext = EGL14.eglCreateContext(eglDisplay, configs[0], EGL14.EGL_NO_CONTEXT, ctxAttribs, 0)
            if (eglContext === EGL14.EGL_NO_CONTEXT) throw IllegalStateException("EGL 上下文创建失败")

            val surfAttribs = intArrayOf(EGL14.EGL_NONE)
            eglSurface = EGL14.eglCreateWindowSurface(eglDisplay, configs[0], outputSurface, surfAttribs, 0)
            if (eglSurface === EGL14.EGL_NO_SURFACE) throw IllegalStateException("EGL WindowSurface 创建失败")

            if (!EGL14.eglMakeCurrent(eglDisplay, eglSurface, eglSurface, eglContext)) {
                throw IllegalStateException("eglMakeCurrent 失败")
            }

            val quadVerts = floatArrayOf(
                -1f, -1f,
                1f, -1f,
                -1f, 1f,
                1f, 1f,
            )
            val quadTex = floatArrayOf(
                0f, 0f,
                1f, 0f,
                0f, 1f,
                1f, 1f,
            )
            vertexBuf = ByteBuffer.allocateDirect(quadVerts.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply {
                put(quadVerts); position(0)
            }
            texBuf = ByteBuffer.allocateDirect(quadTex.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply {
                put(quadTex); position(0)
            }

            val texIds = IntArray(1)
            GLES20.glGenTextures(1, texIds, 0)
            oesTexId = texIds[0]
            GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, oesTexId)
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)

            val vsSrc = """
                uniform mat4 uMVPMatrix;
                uniform mat4 uSTMatrix;
                attribute vec4 aPosition;
                attribute vec4 aTextureCoord;
                varying vec2 vTextureCoord;
                void main() {
                    gl_Position = uMVPMatrix * aPosition;
                    vTextureCoord = (uSTMatrix * aTextureCoord).xy;
                }
            """.trimIndent()
            val fsSrc = """
                #extension GL_OES_EGL_image_external : require
                precision mediump float;
                varying vec2 vTextureCoord;
                uniform samplerExternalOES sTexture;
                void main() {
                    gl_FragColor = texture2D(sTexture, vTextureCoord);
                }
            """.trimIndent()
            program = buildProgram(vsSrc, fsSrc)
            aPosLoc = GLES20.glGetAttribLocation(program, "aPosition")
            aTexLoc = GLES20.glGetAttribLocation(program, "aTextureCoord")
            uMvpLoc = GLES20.glGetUniformLocation(program, "uMVPMatrix")
            uStLoc = GLES20.glGetUniformLocation(program, "uSTMatrix")
            Matrix.setIdentityM(mvpMatrix, 0)
            Matrix.setIdentityM(stMatrix, 0)

            surfaceTexture = SurfaceTexture(oesTexId)
            surfaceTexture.setOnFrameAvailableListener({
                synchronized(frameLock) {
                    frameAvailable = true
                    frameLock.notifyAll()
                }
            }, callbackHandler)
        }

        fun resetFrameLatch() {
            synchronized(frameLock) {
                frameAvailable = false
            }
        }

        fun awaitNewFrame(timeoutMs: Long) {
            val deadline = System.currentTimeMillis() + timeoutMs
            synchronized(frameLock) {
                while (!frameAvailable) {
                    val remain = deadline - System.currentTimeMillis()
                    if (remain <= 0L) {
                        throw IllegalStateException("等待解码器视频帧超时 (${timeoutMs}ms)")
                    }
                    frameLock.wait(remain)
                }
                frameAvailable = false
            }
        }

        fun drawFrameAndSwap(presentationTimeNs: Long) {
            surfaceTexture.updateTexImage()
            surfaceTexture.getTransformMatrix(stMatrix)

            GLES20.glViewport(0, 0, width, height)
            GLES20.glClearColor(0f, 0f, 0f, 1f)
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)

            GLES20.glUseProgram(program)
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
            GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, oesTexId)

            GLES20.glEnableVertexAttribArray(aPosLoc)
            GLES20.glVertexAttribPointer(aPosLoc, 2, GLES20.GL_FLOAT, false, 0, vertexBuf)
            GLES20.glEnableVertexAttribArray(aTexLoc)
            GLES20.glVertexAttribPointer(aTexLoc, 2, GLES20.GL_FLOAT, false, 0, texBuf)

            GLES20.glUniformMatrix4fv(uMvpLoc, 1, false, mvpMatrix, 0)
            GLES20.glUniformMatrix4fv(uStLoc, 1, false, stMatrix, 0)

            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)

            GLES20.glDisableVertexAttribArray(aPosLoc)
            GLES20.glDisableVertexAttribArray(aTexLoc)

            EGLExt.eglPresentationTimeANDROID(eglDisplay, eglSurface, presentationTimeNs)
            EGL14.eglSwapBuffers(eglDisplay, eglSurface)
        }

        fun release() {
            try { surfaceTexture.setOnFrameAvailableListener(null) } catch (_: Throwable) {}
            try { surfaceTexture.release() } catch (_: Throwable) {}
            if (eglDisplay !== EGL14.EGL_NO_DISPLAY) {
                if (program != 0) GLES20.glDeleteProgram(program)
                if (oesTexId != 0) GLES20.glDeleteTextures(1, intArrayOf(oesTexId), 0)
                EGL14.eglMakeCurrent(eglDisplay, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
                if (eglSurface !== EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(eglDisplay, eglSurface)
                if (eglContext !== EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(eglDisplay, eglContext)
                EGL14.eglReleaseThread()
                EGL14.eglTerminate(eglDisplay)
            }
            eglDisplay = EGL14.EGL_NO_DISPLAY
            eglContext = EGL14.EGL_NO_CONTEXT
            eglSurface = EGL14.EGL_NO_SURFACE
        }

        private fun compileShader(type: Int, src: String): Int {
            val s = GLES20.glCreateShader(type)
            GLES20.glShaderSource(s, src)
            GLES20.glCompileShader(s)
            val status = IntArray(1)
            GLES20.glGetShaderiv(s, GLES20.GL_COMPILE_STATUS, status, 0)
            if (status[0] == 0) {
                val info = GLES20.glGetShaderInfoLog(s)
                GLES20.glDeleteShader(s)
                throw IllegalStateException("GLES 着色器编译失败: $info")
            }
            return s
        }

        private fun buildProgram(vsSrc: String, fsSrc: String): Int {
            val vs = compileShader(GLES20.GL_VERTEX_SHADER, vsSrc)
            val fs = compileShader(GLES20.GL_FRAGMENT_SHADER, fsSrc)
            val p = GLES20.glCreateProgram()
            GLES20.glAttachShader(p, vs)
            GLES20.glAttachShader(p, fs)
            GLES20.glLinkProgram(p)
            val status = IntArray(1)
            GLES20.glGetProgramiv(p, GLES20.GL_LINK_STATUS, status, 0)
            GLES20.glDeleteShader(vs)
            GLES20.glDeleteShader(fs)
            if (status[0] == 0) {
                val info = GLES20.glGetProgramInfoLog(p)
                GLES20.glDeleteProgram(p)
                throw IllegalStateException("GLES 程序链接失败: $info")
            }
            return p
        }
    }
}
