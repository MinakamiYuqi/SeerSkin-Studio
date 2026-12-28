package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.tan

/**
 * Pure-Kotlin bundle patchers for Android v1.7.0 Style & Scene Studio (JVM-testable!):
 *  1. Unified SpriteAtlas + standalone Texture2D extractor & lossless patcher
 *     (NameCards, Player Avatars, Avatar Frames, 81 Static Emojis, Pet Art)
 *  2. Lobby 3 Dynamic Backgrounds (`game_spine_mainpanel`: BG1 / BG2 / BG3) wallpaper & official swap
 *  3. Real In-Game Battle Arena Background (`Scene_SC_PVE` Layer-9 full-screen 2D unlit wallpaper)
 */
object StyleBundlePatcher {

    private const val CLASS_GAME_OBJECT = 1
    private const val CLASS_TRANSFORM = 4
    private const val CLASS_CAMERA = 20
    private const val CLASS_MATERIAL = 21
    private const val CLASS_TEXTURE2D = 28
    private const val CLASS_RENDER_SETTINGS = 104
    private const val CLASS_MONO_BEHAVIOUR = 114
    private const val CLASS_ASSET_BUNDLE = 142
    private const val CLASS_SPRITE = 213
    private const val CLASS_SPRITE_ATLAS = 687078895

    @Suppress("UNCHECKED_CAST")
    private fun normRdk(rdk: Any?): String {
        val pair = rdk as? List<Any?> ?: return ""
        if (pair.size < 2) return ""
        val first = pair[0] as? Map<String, Any?> ?: return ""
        val sb = StringBuilder()
        for (i in 0..3) {
            sb.append(((first["data[$i]"] as? Number)?.toLong() ?: 0L)).append(':')
        }
        sb.append((pair[1] as? Number)?.toLong() ?: 0L)
        return sb.toString()
    }

    data class SpriteRectInfo(
        val name: String,
        val texPathId: Long,
        val rectX: Int,
        val rectY: Int, // Unity bottom-up Y
        val rectW: Int,
        val rectH: Int,
        val packedRotation: Int, // 0=none, 4=cw90, 2=rot180, 3=cw270
    )

    data class RgbaImage(
        val rgba: ByteArray, // top-down straight RGBA
        val width: Int,
        val height: Int,
    )

    // ------------------------------------------------------------------
    // 1. SpriteAtlas & Standalone Texture2D Extraction / Patching
    // ------------------------------------------------------------------
    @Suppress("UNCHECKED_CAST")
    fun listSpritesInBundle(bundleBytes: ByteArray): List<SpriteRectInfo> {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)

        // 1) Read SpriteAtlas (ClassID 687078895) m_RenderDataMap for true packed texture & rect!
        //    In Unity 2022 SpriteAtlas bundles, Sprite.m_RD.textureRect is often (0,0,w,h) with texPid=0;
        //    the REAL atlas page & coordinates live in SpriteAtlas.m_RenderDataMap keyed by m_RenderDataKey!
        val atlasMap = HashMap<String, Map<String, Any?>>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_SPRITE_ATLAS) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = try {
                UnityTypeTree.readObject(root, sf.objectBytes(obj))
            } catch (_: Throwable) {
                continue
            }
            val rdm = tt["m_RenderDataMap"] as? List<Any?> ?: continue
            for (ent in rdm) {
                val pair = ent as? List<Any?> ?: continue
                val key = normRdk(pair.getOrNull(0))
                val v = pair.getOrNull(1) as? Map<String, Any?> ?: continue
                if (key.isNotEmpty()) atlasMap[key] = v
            }
        }

        val out = ArrayList<SpriteRectInfo>()
        for (obj in sf.objects) {
            if (obj.classId != CLASS_SPRITE) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = try {
                UnityTypeTree.readObject(root, sf.objectBytes(obj))
            } catch (_: Throwable) {
                continue
            }
            val name = (tt["m_Name"] as? String).orEmpty()
            if (name.isEmpty()) continue
            val rdk = normRdk(tt["m_RenderDataKey"])
            val atlasEntry = if (rdk.isNotEmpty()) atlasMap[rdk] else null
            val rd = atlasEntry ?: (tt["m_RD"] as? Map<String, Any?>) ?: continue

            val texPtr = rd["texture"] as? Map<String, Any?>
            val texPid = (texPtr?.get("m_PathID") as? Number)?.toLong() ?: 0L
            val rect = (rd["textureRect"] as? Map<String, Any?>)
                ?: (tt["m_Rect"] as? Map<String, Any?>)
                ?: continue
            val rx = ((rect["x"] as? Number)?.toFloat() ?: 0f).roundToInt()
            val ry = ((rect["y"] as? Number)?.toFloat() ?: 0f).roundToInt()
            val rw = ((rect["width"] as? Number)?.toFloat() ?: 0f).roundToInt()
            val rh = ((rect["height"] as? Number)?.toFloat() ?: 0f).roundToInt()
            val settingsRaw = (rd["settingsRaw"] as? Number)?.toInt() ?: 0
            val rot = (settingsRaw ushr 2) and 0xF
            if (rw > 0 && rh > 0) {
                out.add(SpriteRectInfo(name, texPid, rx, ry, rw, rh, rot))
            }
        }
        return out
    }

    /**
     * Extract a named Sprite (from SpriteAtlas `sactx-*` or standalone Texture2D) as top-down RGBA.
     */
    fun extractSpriteOrTextureRgba(bundleBytes: ByteArray, itemName: String): RgbaImage {
        val bundle = UnityFsBundle.unpack(bundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val texList = UnityFsBundle.listTexture2Ds(sf)

        // 1) Try standalone Texture2D match first
        val directTex = texList.firstOrNull { it.name.equals(itemName, ignoreCase = true) }
        if (directTex != null) {
            val rgba = UnityFsBundle.decodeTexture2DToRgba(bundle, directTex)
            return RgbaImage(rgba, directTex.width, directTex.height)
        }

        // 2) Try Sprite inside SpriteAtlas
        val sprites = listSpritesInBundle(bundleBytes)
        val sp = sprites.firstOrNull { it.name.equals(itemName, ignoreCase = true) }
            ?: throw IllegalArgumentException("包内未找到贴图或精灵：$itemName")
        val atlasTex = texList.firstOrNull { it.obj.pathId == sp.texPathId }
            ?: texList.firstOrNull { it.name.startsWith("sactx-", ignoreCase = true) }
            ?: texList.firstOrNull()
            ?: throw IllegalStateException("未找到 Sprite '$itemName' 对应的图集纹理")
        val atlasRgba = UnityFsBundle.decodeTexture2DToRgba(bundle, atlasTex)
        return cropAtlasRect(atlasRgba, atlasTex.width, atlasTex.height, sp)
    }

    private fun unrotatePackedCrop(img: RgbaImage, packedRot: Int): RgbaImage {
        val w = img.width
        val h = img.height
        val src = img.rgba
        return when (packedRot) {
            1 -> { // FlipH
                val out = ByteArray(src.size)
                for (y in 0 until h) for (x in 0 until w) {
                    val si = (y * w + (w - 1 - x)) * 4
                    val di = (y * w + x) * 4
                    System.arraycopy(src, si, out, di, 4)
                }
                RgbaImage(out, w, h)
            }
            2 -> { // FlipV
                val out = ByteArray(src.size)
                for (y in 0 until h) {
                    System.arraycopy(src, (h - 1 - y) * w * 4, out, y * w * 4, w * 4)
                }
                RgbaImage(out, w, h)
            }
            3 -> { // Rotate 180
                val out = ByteArray(src.size)
                for (y in 0 until h) for (x in 0 until w) {
                    val si = ((h - 1 - y) * w + (w - 1 - x)) * 4
                    val di = (y * w + x) * 4
                    System.arraycopy(src, si, out, di, 4)
                }
                RgbaImage(out, w, h)
            }
            4 -> { // PIL rotate(90, expand=True) = 90 deg CCW -> dst(w'=h, h'=w): dst(x', y') = src(w-1-y', x')
                val dw = h
                val dh = w
                val out = ByteArray(src.size)
                for (dy in 0 until dh) for (dx in 0 until dw) {
                    val sx = w - 1 - dy
                    val sy = dx
                    System.arraycopy(src, (sy * w + sx) * 4, out, (dy * dw + dx) * 4, 4)
                }
                RgbaImage(out, dw, dh)
            }
            else -> img
        }
    }

    private fun rerotateForAtlas(img: RgbaImage, packedRot: Int): RgbaImage {
        val w = img.width
        val h = img.height
        val src = img.rgba
        return when (packedRot) {
            1, 2, 3 -> unrotatePackedCrop(img, packedRot)
            4 -> { // PIL rotate(-90, expand=True) = 90 deg CW -> dst(w'=h, h'=w): dst(x', y') = src(y', h-1-x')
                val dw = h
                val dh = w
                val out = ByteArray(src.size)
                for (dy in 0 until dh) for (dx in 0 until dw) {
                    val sx = dy
                    val sy = h - 1 - dx
                    System.arraycopy(src, (sy * w + sx) * 4, out, (dy * dw + dx) * 4, 4)
                }
                RgbaImage(out, dw, dh)
            }
            else -> img
        }
    }

    private fun cropAtlasRect(
        atlasRgba: ByteArray,
        atlasW: Int,
        atlasH: Int,
        sp: SpriteRectInfo,
    ): RgbaImage {
        val x0 = sp.rectX.coerceIn(0, atlasW)
        val y0Top = (atlasH - sp.rectY - sp.rectH).coerceIn(0, atlasH)
        val w = sp.rectW.coerceIn(1, atlasW - x0)
        val h = sp.rectH.coerceIn(1, atlasH - y0Top)
        val out = ByteArray(w * h * 4)
        for (y in 0 until h) {
            val srcOff = ((y0Top + y) * atlasW + x0) * 4
            val dstOff = y * w * 4
            System.arraycopy(atlasRgba, srcOff, out, dstOff, w * 4)
        }
        return unrotatePackedCrop(RgbaImage(out, w, h), sp.packedRotation)
    }

    /**
     * Pure-Kotlin bilinear RGBA resizer (cover / contain / stretch) for JVM + Android consistency.
     */
    fun resizeRgba(src: RgbaImage, dstW: Int, dstH: Int, fitMode: String = "cover"): RgbaImage {
        val tw = max(1, dstW)
        val th = max(1, dstH)
        if (src.width == tw && src.height == th) {
            return RgbaImage(src.rgba.copyOf(), tw, th)
        }
        val out = ByteArray(tw * th * 4)
        val sw = src.width.toDouble()
        val sh = src.height.toDouble()

        val scaleX: Double
        val scaleY: Double
        var offX = 0.0
        var offY = 0.0
        when (fitMode) {
            "stretch" -> {
                scaleX = sw / tw
                scaleY = sh / th
            }
            "contain" -> {
                val s = min(tw / sw, th / sh)
                val dw = sw * s
                val dh = sh * s
                offX = (tw - dw) * 0.5
                offY = (th - dh) * 0.5
                scaleX = 1.0 / s
                scaleY = 1.0 / s
            }
            else -> { // cover
                val s = max(tw / sw, th / sh)
                val dw = sw * s
                val dh = sh * s
                offX = (tw - dw) * 0.5
                offY = (th - dh) * 0.5
                scaleX = 1.0 / s
                scaleY = 1.0 / s
            }
        }

        val maxSx = src.width - 1
        val maxSy = src.height - 1
        for (y in 0 until th) {
            val fy = (y + 0.5 - offY) * scaleY - 0.5
            if (fitMode == "contain" && (fy < -0.5 || fy > sh - 0.5)) continue
            val sy0 = floor(fy).toInt().coerceIn(0, maxSy)
            val sy1 = (sy0 + 1).coerceIn(0, maxSy)
            val wy = (fy - sy0).coerceIn(0.0, 1.0)
            val row0 = sy0 * src.width
            val row1 = sy1 * src.width
            val dstRow = y * tw
            for (x in 0 until tw) {
                val fx = (x + 0.5 - offX) * scaleX - 0.5
                if (fitMode == "contain" && (fx < -0.5 || fx > sw - 0.5)) continue
                val sx0 = floor(fx).toInt().coerceIn(0, maxSx)
                val sx1 = (sx0 + 1).coerceIn(0, maxSx)
                val wx = (fx - sx0).coerceIn(0.0, 1.0)

                val i00 = (row0 + sx0) * 4
                val i10 = (row0 + sx1) * 4
                val i01 = (row1 + sx0) * 4
                val i11 = (row1 + sx1) * 4

                val w00 = (1.0 - wx) * (1.0 - wy)
                val w10 = wx * (1.0 - wy)
                val w01 = (1.0 - wx) * wy
                val w11 = wx * wy

                val di = (dstRow + x) * 4
                for (c in 0 until 4) {
                    val v = (src.rgba[i00 + c].toInt() and 0xFF) * w00 +
                        (src.rgba[i10 + c].toInt() and 0xFF) * w10 +
                        (src.rgba[i01 + c].toInt() and 0xFF) * w01 +
                        (src.rgba[i11 + c].toInt() and 0xFF) * w11
                    out[di + c] = v.roundToInt().coerceIn(0, 255).toByte()
                }
            }
        }
        return RgbaImage(out, tw, th)
    }

    /**
     * Patch one or more items (standalone Texture2Ds OR SpriteAtlas sub-rects) inside a bundle.
     * Supports both custom RGBA images and intra-bundle official swaps (`targetName -> sourceName`).
     */
    @Suppress("UNCHECKED_CAST")
    fun patchSpritesOrTexturesInBundle(
        origBundleBytes: ByteArray,
        customItems: Map<String, RgbaImage> = emptyMap(),
        swapItems: Map<String, String> = emptyMap(),
        fitMode: String = "cover",
        overrideTargetSize: Pair<Int, Int>? = null,
        astcQuality: Float = 10.0f,
    ): ByteArray {
        if (customItems.isEmpty() && swapItems.isEmpty()) return origBundleBytes
        val bundle = UnityFsBundle.unpack(origBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val allTex = UnityFsBundle.listTexture2Ds(sf)
        val texByLow = allTex.associateBy { it.name.lowercase() }
        val texByPid = allTex.associateBy { it.obj.pathId }
        val sprites = listSpritesInBundle(origBundleBytes)
        val spByLow = sprites.associateBy { it.name.lowercase() }

        // Group patches by underlying Texture2D pathId
        val standalonePatches = LinkedHashMap<Long, Triple<Int, Int, ByteArray>>() // texPid -> (w, h, rgba)
        val atlasEdits = LinkedHashMap<Long, MutableList<Pair<SpriteRectInfo, RgbaImage>>>()

        fun queueImage(targetName: String, img: RgbaImage) {
            val low = targetName.lowercase()
            val direct = texByLow[low]
            if (direct != null) {
                val tw = overrideTargetSize?.first ?: direct.width
                val th = overrideTargetSize?.second ?: direct.height
                val fitted = resizeRgba(img, tw, th, fitMode)
                standalonePatches[direct.obj.pathId] = Triple(tw, th, fitted.rgba)
                return
            }
            val sp = spByLow[low]
                ?: throw IllegalArgumentException("目标包中未找到贴图或精灵：$targetName")
            val atlasTex = texByPid[sp.texPathId]
                ?: allTex.firstOrNull { it.name.startsWith("sactx-", ignoreCase = true) }
                ?: allTex.firstOrNull()
                ?: throw IllegalStateException("找不到精灵 '$targetName' 所属图集")
            val uprightW = if (sp.packedRotation == 4) sp.rectH else sp.rectW
            val uprightH = if (sp.packedRotation == 4) sp.rectW else sp.rectH
            val fittedUpright = resizeRgba(img, uprightW, uprightH, fitMode)
            val packedImg = rerotateForAtlas(fittedUpright, sp.packedRotation)
            atlasEdits.getOrPut(atlasTex.obj.pathId) { ArrayList() }.add(sp to packedImg)
        }

        // Decode atlas cache for swaps
        val decodedAtlasCache = HashMap<Long, ByteArray>()
        fun getDecodedAtlas(tex: UnityFsBundle.Texture2DInfo): ByteArray =
            decodedAtlasCache.getOrPut(tex.obj.pathId) { UnityFsBundle.decodeTexture2DToRgba(bundle, tex) }

        for ((tgt, src) in swapItems) {
            val srcLow = src.lowercase()
            val srcImg = texByLow[srcLow]?.let { t ->
                RgbaImage(getDecodedAtlas(t), t.width, t.height)
            } ?: spByLow[srcLow]?.let { sp ->
                val at = texByPid[sp.texPathId] ?: allTex.first()
                cropAtlasRect(getDecodedAtlas(at), at.width, at.height, sp)
            } ?: throw IllegalArgumentException("源贴图或精灵不存在：$src")
            queueImage(tgt, srcImg)
        }

        for ((tgt, img) in customItems) {
            queueImage(tgt, img)
        }

        // Apply atlas edits onto decoded full-atlas RGBA buffers
        for ((texPid, edits) in atlasEdits) {
            val atlasTex = texByPid[texPid] ?: continue
            val buf = getDecodedAtlas(atlasTex).copyOf()
            for ((sp, img) in edits) {
                val x0 = sp.rectX.coerceIn(0, atlasTex.width)
                val y0Top = (atlasTex.height - sp.rectY - sp.rectH).coerceIn(0, atlasTex.height)
                val copyW = min(img.width, atlasTex.width - x0)
                val copyH = min(img.height, atlasTex.height - y0Top)
                for (y in 0 until copyH) {
                    val srcOff = y * img.width * 4
                    val dstOff = ((y0Top + y) * atlasTex.width + x0) * 4
                    System.arraycopy(img.rgba, srcOff, buf, dstOff, copyW * 4)
                }
            }
            standalonePatches[texPid] = Triple(atlasTex.width, atlasTex.height, buf)
        }

        // Write modified Texture2Ds back into .resS & TypeTree
        var resNode = bundle.findNodeBySuffix(".resS")
        val resOut = ByteArrayOutputStream((resNode?.data?.size ?: 0) + 65536)
        if (resNode != null) resOut.write(resNode.data)
        val resFileName = resNode?.name ?: "${mainNode.name}.resS"
        val resArchivePath = "archive:/${mainNode.name}/$resFileName"
        val reps = LinkedHashMap<Long, ByteArray>()

        for ((texPid, triple) in standalonePatches) {
            val tex = texByPid[texPid] ?: continue
            val (w, h, rgba) = triple
            val targetFmt = if (tex.textureFormat in 48..59 || tex.textureFormat == 4) {
                tex.textureFormat
            } else {
                4 // RGBA32 fallback
            }
            val encoded = UnityFsBundle.encodeRgbaToTexFn(rgba, w, h, targetFmt, astcQuality)
            val root = types.getOrNull(tex.obj.typeId)?.rootNode
            if (w == tex.width && h == tex.height && targetFmt == tex.textureFormat &&
                tex.mipCount <= 1 && encoded.size == tex.streamSize && resNode != null
            ) {
                val cur = resOut.toByteArray()
                System.arraycopy(encoded, 0, cur, tex.streamOffset.toInt(), encoded.size)
                resOut.reset()
                resOut.write(cur)
                continue
            }
            val pad = (-resOut.size()) and 15
            if (pad > 0) resOut.write(ByteArray(pad))
            val newOff = resOut.size().toLong()
            resOut.write(encoded)
            if (root != null) {
                val tt = UnityTypeTree.readObject(root, sf.objectBytes(tex.obj))
                tt["m_Width"] = w
                tt["m_Height"] = h
                tt["m_CompleteImageSize"] = encoded.size
                tt["m_TextureFormat"] = targetFmt
                tt["m_MipCount"] = 1
                tt["image data"] = ByteArray(0)
                val ts = tt["m_TextureSettings"] as? MutableMap<String, Any?>
                if (ts != null && overrideTargetSize != null) {
                    ts["m_WrapU"] = 1
                    ts["m_WrapV"] = 1
                    ts["m_FilterMode"] = 1
                }
                val sd = (tt["m_StreamData"] as? MutableMap<String, Any?>) ?: LinkedHashMap<String, Any?>().also {
                    tt["m_StreamData"] = it
                }
                sd["offset"] = newOff
                sd["size"] = encoded.size
                sd["path"] = resArchivePath
                reps[tex.obj.pathId] = UnityTypeTree.writeObject(root, tt)
            }
        }

        val finalRes = resOut.toByteArray()
        if (resNode != null) {
            resNode.data = finalRes
        } else if (finalRes.isNotEmpty()) {
            bundle.nodes.add(UnityFsBundle.DirNode(resFileName, 0, finalRes))
        }
        if (reps.isNotEmpty()) {
            mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, reps)
        }
        return UnityFsBundle.pack(bundle)
    }

    // ------------------------------------------------------------------
    // 2. Lobby Dynamic Background (`game_spine_mainpanel`: BG1 / BG2 / BG3)
    // ------------------------------------------------------------------
    /**
     * Replace one lobby Spine slot (`BG1`/`BG2`/`BG3`) with a crisp 1724x798 custom wallpaper.
     */
    fun patchLobbyBgWallpaperInBundle(
        curBundleBytes: ByteArray,
        prefix: String,
        slotId: String,
        wallpaper: RgbaImage,
        fitMode: String = "cover",
        astcQuality: Float = 10.0f,
    ): ByteArray {
        val fitted = resizeRgba(wallpaper, 1724, 798, fitMode)
        UnityFsBundle.premultiplyRgbaInPlace(fitted.rgba)
        // 1) Patch Texture2D(prefix) to 1724x798
        val afterTex = patchSpritesOrTexturesInBundle(
            origBundleBytes = curBundleBytes,
            customItems = mapOf(prefix to fitted),
            fitMode = "stretch",
            overrideTargetSize = 1724 to 798,
            astcQuality = astcQuality,
        )
        // 2) Patch TextAsset("$prefix.atlas") and TextAsset(prefix)
        val (atlasBytes, skelBytes) = StyleTables.buildLobbyWallpaperAtlasAndSkel(prefix, slotId)
        val bundle = UnityFsBundle.unpack(afterTex)
        val replaced = UnityFsBundle.replaceTextAssetsInBundle(
            bundle,
            mapOf(
                "$prefix.atlas" to atlasBytes,
                prefix to skelBytes,
            ),
        )
        require(replaced >= 2) {
            "主页背景包中未能定位 $prefix 的 Spine 文本资产（仅替换 $replaced 项）"
        }
        return UnityFsBundle.pack(bundle)
    }

    /**
     * Swap one official animated lobby background slot (`BG1`/`BG2`/`BG3`) to another official animated slot.
     */
    @Suppress("UNCHECKED_CAST")
    fun swapLobbyBgOfficialInBundle(
        curBundleBytes: ByteArray,
        pristineBundleBytes: ByteArray,
        targetPrefix: String,
        sourcePrefix: String,
    ): ByteArray {
        val srcKey = "assets/game/spine/mainpanel/${sourcePrefix.lowercase()}_skeletondata.asset"
        val tgtKey = "assets/game/spine/mainpanel/${targetPrefix.lowercase()}_skeletondata.asset"

        // Read pristine source container entry & SkeletonDataAsset references
        val refBundle = UnityFsBundle.unpack(pristineBundleBytes)
        val refMain = refBundle.mainSerializedNode()
        val refSf = UnityFsBundle.parseSerializedFile(refMain.data)
        val refTypes = UnityTypeTree.parseTypesFromSerializedFile(refMain.data)
        var srcContainerVal: Any? = null
        var srcSkelJson: Any? = null
        var srcAtlasAssets: Any? = null

        for (obj in refSf.objects) {
            val root = refTypes.getOrNull(obj.typeId)?.rootNode ?: continue
            if (obj.classId == CLASS_ASSET_BUNDLE) {
                val tt = UnityTypeTree.readObject(root, refSf.objectBytes(obj))
                val cont = tt["m_Container"] as? List<List<Any?>> ?: emptyList()
                for (pair in cont) {
                    if (pair.size >= 2 && (pair[0] as? String).equals(srcKey, ignoreCase = true)) {
                        srcContainerVal = pair[1]
                        break
                    }
                }
            } else if (obj.classId == CLASS_MONO_BEHAVIOUR) {
                val tt = try {
                    UnityTypeTree.readObject(root, refSf.objectBytes(obj))
                } catch (_: Throwable) {
                    continue
                }
                if ((tt["m_Name"] as? String).equals("${sourcePrefix}_SkeletonData", ignoreCase = true)) {
                    srcSkelJson = tt["skeletonJSON"]
                    srcAtlasAssets = tt["atlasAssets"]
                }
            }
        }
        require(srcContainerVal != null && srcSkelJson != null) {
            "未在 game_spine_mainpanel 中找到源动态背景 $sourcePrefix"
        }

        // Apply onto current bundle
        val curBundle = UnityFsBundle.unpack(curBundleBytes)
        val curMain = curBundle.mainSerializedNode()
        val curSf = UnityFsBundle.parseSerializedFile(curMain.data)
        val curTypes = UnityTypeTree.parseTypesFromSerializedFile(curMain.data)
        val reps = LinkedHashMap<Long, ByteArray>()

        for (obj in curSf.objects) {
            val root = curTypes.getOrNull(obj.typeId)?.rootNode ?: continue
            if (obj.classId == CLASS_ASSET_BUNDLE) {
                val tt = UnityTypeTree.readObject(root, curSf.objectBytes(obj))
                val cont = tt["m_Container"] as? MutableList<MutableList<Any?>> ?: continue
                var changed = false
                for (pair in cont) {
                    if (pair.size >= 2 && (pair[0] as? String).equals(tgtKey, ignoreCase = true)) {
                        pair[1] = srcContainerVal
                        changed = true
                    }
                }
                if (changed) reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            } else if (obj.classId == CLASS_MONO_BEHAVIOUR) {
                val tt = try {
                    UnityTypeTree.readObject(root, curSf.objectBytes(obj))
                } catch (_: Throwable) {
                    continue
                }
                if ((tt["m_Name"] as? String).equals("${targetPrefix}_SkeletonData", ignoreCase = true)) {
                    tt["skeletonJSON"] = srcSkelJson
                    if (srcAtlasAssets != null) tt["atlasAssets"] = srcAtlasAssets
                    reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
                }
            }
        }
        require(reps.isNotEmpty()) { "未在 game_spine_mainpanel 中找到目标槽位 $targetPrefix" }
        curMain.data = UnityFsBundle.rebuildSerializedFile(curSf, reps)
        return UnityFsBundle.pack(curBundle)
    }

    // ------------------------------------------------------------------
    // 3. Real In-Game Battle Arena (`Scene_SC_PVE` Full-Screen 2D Wallpaper)
    // ------------------------------------------------------------------
    private fun setPairList(
        pairs: List<Any?>,
        key: String,
        value: Any?,
    ): MutableList<MutableList<Any?>> {
        val out = ArrayList<MutableList<Any?>>(pairs.size + 1)
        var found = false
        for (item in pairs) {
            val p = item as? List<Any?> ?: continue
            if (p.size >= 2 && p[0] == key) {
                out.add(mutableListOf(key, value))
                found = true
            } else if (p.size >= 2) {
                out.add(mutableListOf(p[0], p[1]))
            }
        }
        if (!found) out.add(mutableListOf(key, value))
        return out
    }

    /**
     * Patch `SC_Default_Sky_1` in battle environment material bundle to self-emissive URP/Lit referencing `beijing_02`.
     */
    @Suppress("UNCHECKED_CAST")
    fun patchBattleEnvMaterialToUnlit2D(origMatBundleBytes: ByteArray): ByteArray {
        val bundle = UnityFsBundle.unpack(origMatBundleBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)

        var litShader: Any? = null
        var skyObj: UnityFsBundle.SfObject? = null
        var skyRoot: UnityTypeTree.Node? = null
        var skyTt: MutableMap<String, Any?>? = null

        for (obj in sf.objects) {
            if (obj.classId != CLASS_MATERIAL) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            when (tt["m_Name"] as? String) {
                "Scene_SC_PVE_D_01_E_1" -> litShader = tt["m_Shader"]
                "SC_Default_Sky_1" -> {
                    skyObj = obj
                    skyRoot = root
                    skyTt = tt
                }
            }
        }
        require(skyObj != null && skyRoot != null && skyTt != null && litShader != null) {
            "战斗材质包结构异常，未定位到 SC_Default_Sky_1 或 URP/Lit 着色器"
        }

        val savedProps = (skyTt["m_SavedProperties"] as? MutableMap<String, Any?>)
            ?: LinkedHashMap<String, Any?>().also { skyTt["m_SavedProperties"] = it }
        val origTexEnvs = savedProps["m_TexEnvs"] as? List<Any?> ?: emptyList()

        var beijingPtr: MutableMap<String, Any?>? = null
        for (item in origTexEnvs) {
            val pair = item as? List<Any?> ?: continue
            if (pair.size >= 2 && pair[0] == "_FrontTex") {
                val env = pair[1] as? Map<String, Any?>
                val tex = env?.get("m_Texture") as? Map<String, Any?>
                val pid = (tex?.get("m_PathID") as? Number)?.toLong() ?: 0L
                if (pid != 0L) {
                    beijingPtr = LinkedHashMap(tex)
                    break
                }
            }
        }
        if (beijingPtr == null) {
            beijingPtr = linkedMapOf("m_FileID" to 2, "m_PathID" to 3145959381942488436L)
        }

        fun makeTexEnv(texPtr: Map<String, Any?>): MutableMap<String, Any?> = linkedMapOf(
            "m_Texture" to LinkedHashMap(texPtr),
            "m_Scale" to linkedMapOf("x" to 1.0f, "y" to 1.0f),
            "m_Offset" to linkedMapOf("x" to 0.0f, "y" to 0.0f),
        )
        val zeroPtr = linkedMapOf<String, Any?>("m_FileID" to 0, "m_PathID" to 0L)
        val texSlot = makeTexEnv(beijingPtr)
        val emptySlot = makeTexEnv(zeroPtr)

        skyTt["m_Shader"] = litShader
        skyTt["m_ValidKeywords"] = arrayListOf("_EMISSION")
        skyTt["m_InvalidKeywords"] = ArrayList<String>()
        skyTt["m_CustomRenderQueue"] = -1
        skyTt["stringTagMap"] = arrayListOf(mutableListOf<Any?>("RenderType", "Opaque"))
        savedProps["m_TexEnvs"] = arrayListOf(
            mutableListOf<Any?>("_BaseMap", texSlot),
            mutableListOf<Any?>("_BumpMap", emptySlot),
            mutableListOf<Any?>("_DetailAlbedoMap", emptySlot),
            mutableListOf<Any?>("_DetailMask", emptySlot),
            mutableListOf<Any?>("_DetailNormalMap", emptySlot),
            mutableListOf<Any?>("_EmissionMap", texSlot),
            mutableListOf<Any?>("_MainTex", texSlot),
            mutableListOf<Any?>("_MetallicGlossMap", emptySlot),
            mutableListOf<Any?>("_OcclusionMap", emptySlot),
            mutableListOf<Any?>("_ParallaxMap", emptySlot),
            mutableListOf<Any?>("_SpecGlossMap", emptySlot),
            mutableListOf<Any?>("unity_Lightmaps", emptySlot),
            mutableListOf<Any?>("unity_LightmapsInd", emptySlot),
            mutableListOf<Any?>("unity_ShadowMasks", emptySlot),
        )

        var floats = savedProps["m_Floats"] as? List<Any?> ?: emptyList()
        for ((k, v) in listOf(
            "_AlphaClip" to 0.0f, "_Blend" to 0.0f, "_Cull" to 2.0f, "_DstBlend" to 0.0f,
            "_EnvironmentReflections" to 0.0f, "_Metallic" to 0.0f, "_Smoothness" to 0.0f,
            "_SpecularHighlights" to 0.0f, "_SrcBlend" to 1.0f, "_Surface" to 0.0f,
            "_ZWrite" to 1.0f, "_ReceiveShadows" to 0.0f,
        )) {
            floats = setPairList(floats, k, v)
        }
        savedProps["m_Floats"] = floats

        var colors = savedProps["m_Colors"] as? List<Any?> ?: emptyList()
        val black = linkedMapOf<String, Any?>("r" to 0.0f, "g" to 0.0f, "b" to 0.0f, "a" to 1.0f)
        val white = linkedMapOf<String, Any?>("r" to 1.0f, "g" to 1.0f, "b" to 1.0f, "a" to 1.0f)
        colors = setPairList(colors, "_BaseColor", black)
        colors = setPairList(colors, "_Color", black)
        colors = setPairList(colors, "_EmissionColor", white)
        savedProps["m_Colors"] = colors

        val newBytes = UnityTypeTree.writeObject(skyRoot, skyTt)
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, mapOf(skyObj.pathId to newBytes))
        return UnityFsBundle.pack(bundle)
    }

    private fun quatForward(rot: Map<String, Any?>): Triple<Float, Float, Float> {
        val x = (rot["x"] as? Number)?.toFloat() ?: 0f
        val y = (rot["y"] as? Number)?.toFloat() ?: 0f
        val z = (rot["z"] as? Number)?.toFloat() ?: 0f
        val w = (rot["w"] as? Number)?.toFloat() ?: 1f
        return Triple(
            2f * (x * z + w * y),
            2f * (y * z - w * x),
            1f - 2f * (x * x + y * y),
        )
    }

    /**
     * Patch `Scene_SC_PVE` bundle: align Layer-9 `Quad` full-screen 16:9 to `BgCamera`,
     * hide 3D arena pillars (`Model`) & dust (`VFX`), disable parallax script on `Scenes`, and turn off fog.
     */
    @Suppress("UNCHECKED_CAST")
    fun patchBattleScenePveTo2DWallpaper(origSceneBundleBytes: ByteArray): ByteArray {
        val bundle = UnityFsBundle.unpack(origSceneBundleBytes)
        // Unity Scene bundles store AssetBundle metadata in CAB-* and actual scene GameObjects in BuildPlayer-*
        var sceneNode: UnityFsBundle.DirNode? = null
        var sf: UnityFsBundle.ParsedSerializedFile? = null
        var types: List<UnityTypeTree.ParsedTypeInfo> = emptyList()
        for (node in bundle.nodes) {
            if (node.name.endsWith(".resS") || node.name.endsWith(".resource") || node.data.size < 64) continue
            val candSf = try {
                UnityFsBundle.parseSerializedFile(node.data)
            } catch (_: Throwable) {
                continue
            }
            if (candSf.objects.any { it.classId == CLASS_GAME_OBJECT } && candSf.objects.any { it.classId == CLASS_CAMERA }) {
                sceneNode = node
                sf = candSf
                types = UnityTypeTree.parseTypesFromSerializedFile(node.data)
                break
            }
        }
        val mainNode = sceneNode ?: bundle.mainSerializedNode()
        val parsedSf = sf ?: UnityFsBundle.parseSerializedFile(mainNode.data).also {
            types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        }

        val goObjs = LinkedHashMap<Long, Triple<UnityFsBundle.SfObject, UnityTypeTree.Node, MutableMap<String, Any?>>>()
        val tfByGo = LinkedHashMap<Long, Triple<UnityFsBundle.SfObject, UnityTypeTree.Node, MutableMap<String, Any?>>>()
        val camByGo = LinkedHashMap<Long, MutableMap<String, Any?>>()
        val mbByPid = LinkedHashMap<Long, Triple<UnityFsBundle.SfObject, UnityTypeTree.Node, MutableMap<String, Any?>>>()
        var rsTriple: Triple<UnityFsBundle.SfObject, UnityTypeTree.Node, MutableMap<String, Any?>>? = null

        for (obj in parsedSf.objects) {
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = try {
                UnityTypeTree.readObject(root, parsedSf.objectBytes(obj))
            } catch (_: Throwable) {
                continue
            }
            when (obj.classId) {
                CLASS_GAME_OBJECT -> goObjs[obj.pathId] = Triple(obj, root, tt)
                CLASS_TRANSFORM -> {
                    val gpid = ((tt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                    if (gpid != 0L) tfByGo[gpid] = Triple(obj, root, tt)
                }
                CLASS_CAMERA -> {
                    val gpid = ((tt["m_GameObject"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                    if (gpid != 0L) camByGo[gpid] = tt
                }
                CLASS_MONO_BEHAVIOUR -> mbByPid[obj.pathId] = Triple(obj, root, tt)
                CLASS_RENDER_SETTINGS -> rsTriple = Triple(obj, root, tt)
            }
        }

        val bgCamPid = goObjs.entries.firstOrNull { (it.value.third["m_Name"] as? String) == "BgCamera" }?.key
        val quadPid = goObjs.entries.firstOrNull { (it.value.third["m_Name"] as? String) == "Quad" }?.key
        require(bgCamPid != null && quadPid != null && tfByGo.containsKey(bgCamPid) && tfByGo.containsKey(quadPid)) {
            "Scene_SC_PVE 场景结构异常，未定位到 BgCamera 或 Quad 节点"
        }

        val camTf = tfByGo[bgCamPid]!!.third
        val camPos = (camTf["m_LocalPosition"] as? Map<String, Any?>)
            ?: mapOf("x" to 0f, "y" to 3.05f, "z" to -12.74f)
        val camRot = (camTf["m_LocalRotation"] as? Map<String, Any?>)
            ?: mapOf("x" to 0.0469028f, "y" to 0f, "z" to 0f, "w" to 0.9988995f)
        val fovDeg = (camByGo[bgCamPid]?.get("field of view") as? Number)?.toDouble() ?: 30.0
        val (fx, fy, fz) = quatForward(camRot)
        val dist = 20.0f
        val viewH = (2.0 * dist * tan(Math.toRadians(fovDeg * 0.5)) * 1.01).toFloat()
        val viewW = viewH * (16.0f / 9.0f)

        val reps = LinkedHashMap<Long, ByteArray>()

        // Activate & align Quad
        val (quadGoObj, quadGoRoot, quadGoTt) = goObjs[quadPid]!!
        quadGoTt["m_IsActive"] = true
        reps[quadGoObj.pathId] = UnityTypeTree.writeObject(quadGoRoot, quadGoTt)

        val (quadTfObj, quadTfRoot, quadTfTt) = tfByGo[quadPid]!!
        quadTfTt["m_LocalPosition"] = linkedMapOf(
            "x" to (((camPos["x"] as? Number)?.toFloat() ?: 0f) + dist * fx),
            "y" to (((camPos["y"] as? Number)?.toFloat() ?: 0f) + dist * fy),
            "z" to (((camPos["z"] as? Number)?.toFloat() ?: 0f) + dist * fz),
        )
        quadTfTt["m_LocalRotation"] = LinkedHashMap(camRot)
        quadTfTt["m_LocalScale"] = linkedMapOf("x" to viewW, "y" to viewH, "z" to 1.0f)
        reps[quadTfObj.pathId] = UnityTypeTree.writeObject(quadTfRoot, quadTfTt)

        // Hide 3D arena Model & VFX
        for ((_, triple) in goObjs) {
            val (o, r, tt) = triple
            val nm = tt["m_Name"] as? String
            if ((nm == "Model" || nm == "VFX") && tt["m_IsActive"] == true) {
                tt["m_IsActive"] = false
                reps[o.pathId] = UnityTypeTree.writeObject(r, tt)
            }
        }

        // Disable parallax MonoBehaviour on Scenes root
        for ((_, triple) in goObjs) {
            val tt = triple.third
            if ((tt["m_Name"] as? String) == "Scenes") {
                val comps = tt["m_Component"] as? List<Map<String, Any?>> ?: emptyList()
                for (comp in comps) {
                    val cpid = ((comp["component"] as? Map<String, Any?>)?.get("m_PathID") as? Number)?.toLong() ?: 0L
                    val mb = mbByPid[cpid] ?: continue
                    mb.third["m_Enabled"] = 0
                    reps[mb.first.pathId] = UnityTypeTree.writeObject(mb.second, mb.third)
                }
            }
        }

        // Disable fog for vivid original wallpaper colors
        rsTriple?.let { (o, r, tt) ->
            tt["m_Fog"] = false
            reps[o.pathId] = UnityTypeTree.writeObject(r, tt)
        }

        mainNode.data = UnityFsBundle.rebuildSerializedFile(parsedSf, reps)
        return UnityFsBundle.pack(bundle)
    }
}
