package com.minakami.seerskin.core

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.zip.CRC32

/**
 * Pure-Kotlin YooAsset 1.5.2 binary manifest parser, in-place patcher & __info helper.
 * Mirrors seer_skin_studio/core/yoo_manifest.py byte-for-byte.
 */
object YooManifest {
    const val MAGIC = 0x00594F4F // "OOY\0" LE

    val PACKAGES = listOf(
        "PetAnimPackage",
        "DefaultPackage",
        "ConfigPackage",
        "FollowPackage",
        "StartupPackage",
    )

    data class AssetRecord(
        val address: String,
        val assetPath: String,
        val assetGuid: String,
        val bundleId: Int,
        val dependIds: IntArray,
    )

    data class BundleRecord(
        val index: Int,
        val name: String,
        val unityCrc: Int,
        val fhash: String,
        val fcrc: String,
        val fsize: Long,
        val isRaw: Boolean,
        val loadMethod: Int,
        val tags: List<String>,
        val refIds: IntArray,
        val off: Int,
        val fhashOff: Int,
        val fcrcOff: Int,
        val fsizeOff: Int,
    )

    data class PatchUpdate(
        val bundle: BundleRecord,
        val newFhash: String,
        val newFcrc: String,
        val newFsize: Long,
    )

    class ParsedManifest(
        val fileVersion: String,
        val enableAddressable: Boolean,
        val locationToLower: Boolean,
        val includeAssetGuid: Boolean,
        val outputNameStyle: Int,
        val packageName: String,
        val packageVersion: String,
        val assets: List<Pair<String, Int>>,
        val bundles: List<BundleRecord>,
        val assetRecords: List<AssetRecord> = emptyList(),
    ) {
        val assetByPath: Map<String, Int> = assets.toMap()
        val assetByLower: Map<String, Pair<String, Int>> =
            assets.associate { (p, id) -> p.lowercase() to (p to id) }
        val assetRecordByLower: Map<String, AssetRecord> =
            assetRecords.associateBy { it.assetPath.lowercase() }
        val bundleByName: Map<String, BundleRecord> = bundles.associateBy { it.name }

        fun findAsset(assetPath: String): Pair<String, BundleRecord>? {
            assetByPath[assetPath]?.let { return assetPath to bundles[it] }
            assetByLower[assetPath.lowercase()]?.let { (orig, id) -> return orig to bundles[id] }
            return null
        }

        fun findAssetRecord(assetPath: String): AssetRecord? =
            assetRecordByLower[assetPath.lowercase()]
    }

    private class LeReader(private val buf: ByteArray) {
        var pos: Int = 0
        private val bb = ByteBuffer.wrap(buf).order(ByteOrder.LITTLE_ENDIAN)

        fun u8(): Int = buf[pos++].toInt() and 0xFF
        fun bool(): Boolean = u8() != 0
        fun u16(): Int {
            val v = bb.getShort(pos).toInt() and 0xFFFF
            pos += 2
            return v
        }
        fun u32(): Int {
            val v = bb.getInt(pos)
            pos += 4
            return v
        }
        fun i32(): Int = u32()
        fun i64(): Long {
            val v = bb.getLong(pos)
            pos += 8
            return v
        }
        fun str(): String {
            val len = u16()
            val s = String(buf, pos, len, Charsets.UTF_8)
            pos += len
            return s
        }
        fun strList(): List<String> {
            val cnt = u16()
            if (cnt == 0) return emptyList()
            val list = ArrayList<String>(cnt)
            repeat(cnt) { list.add(str()) }
            return list
        }
        fun i32Array(): IntArray {
            val cnt = u16()
            if (cnt == 0) return IntArray(0)
            val arr = IntArray(cnt)
            for (i in 0 until cnt) arr[i] = i32()
            return arr
        }
    }

    fun parse(raw: ByteArray): ParsedManifest {
        val r = LeReader(raw)
        val magic = r.u32()
        require(magic == MAGIC) { "Invalid YooAsset manifest magic: 0x${magic.toString(16)}" }

        val fileVersion = r.str()
        val enableAddressable = r.bool()
        val locationToLower = r.bool()
        val includeAssetGuid = r.bool()
        val outputNameStyle = r.i32()
        val pkgName = r.str()
        val pkgVer = r.str()

        val assetCount = r.i32()
        val assets = ArrayList<Pair<String, Int>>(assetCount)
        val assetRecords = ArrayList<AssetRecord>(assetCount)
        repeat(assetCount) {
            val addr = if (enableAddressable) r.str() else ""
            val assetPath = r.str()
            val guid = if (includeAssetGuid) r.str() else ""
            val bundleId = r.i32()
            val dependIds = r.i32Array()
            assets.add(assetPath to bundleId)
            assetRecords.add(AssetRecord(addr, assetPath, guid, bundleId, dependIds))
        }

        val bundleCount = r.i32()
        val bundles = ArrayList<BundleRecord>(bundleCount)
        for (i in 0 until bundleCount) {
            val off = r.pos
            val name = r.str()
            val unityCrc = r.u32()
            val fhashLen = r.u16()
            val fhashOff = r.pos
            val fhash = String(raw, fhashOff, fhashLen, Charsets.UTF_8)
            r.pos += fhashLen

            val fcrcLen = r.u16()
            val fcrcOff = r.pos
            val fcrc = String(raw, fcrcOff, fcrcLen, Charsets.UTF_8)
            r.pos += fcrcLen

            val fsizeOff = r.pos
            val fsize = r.i64()
            val isRaw = r.bool()
            val loadMethod = r.u8()
            val tags = emptyList<String>()
            val refs = r.i32Array()

            bundles.add(
                BundleRecord(
                    index = i,
                    name = name,
                    unityCrc = unityCrc,
                    fhash = fhash,
                    fcrc = fcrc,
                    fsize = fsize,
                    isRaw = isRaw,
                    loadMethod = loadMethod,
                    tags = tags,
                    refIds = refs,
                    off = off,
                    fhashOff = fhashOff,
                    fcrcOff = fcrcOff,
                    fsizeOff = fsizeOff,
                )
            )
        }

        return ParsedManifest(
            fileVersion = fileVersion,
            enableAddressable = enableAddressable,
            locationToLower = locationToLower,
            includeAssetGuid = includeAssetGuid,
            outputNameStyle = outputNameStyle,
            packageName = pkgName,
            packageVersion = pkgVer,
            assets = assets,
            bundles = bundles,
            assetRecords = assetRecords,
        )
    }

    /**
     * In-place fixed-length manifest patch (total byte length remains strictly identical).
     */
    fun patchManifestBytes(raw: ByteArray, updates: List<PatchUpdate>): ByteArray {
        val out = raw.copyOf()
        val bb = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        for (u in updates) {
            val fh = u.newFhash.lowercase().toByteArray(Charsets.US_ASCII)
            val fc = u.newFcrc.lowercase().toByteArray(Charsets.US_ASCII)
            require(fh.size == 32) { "fhash must be 32 ASCII hex chars" }
            require(fc.size == 8) { "fcrc must be 8 ASCII hex chars" }
            System.arraycopy(fh, 0, out, u.bundle.fhashOff, 32)
            System.arraycopy(fc, 0, out, u.bundle.fcrcOff, 8)
            bb.putLong(u.bundle.fsizeOff, u.newFsize)
        }
        return out
    }

    /**
     * Exact variable-length YooAsset 1.5.2 binary manifest serializer.
     * Supports bundle metadata updates, asset dependIds updates, appending/removing virtual bundles & assets.
     */
    fun rebuildManifestBytes(
        manifest: ParsedManifest,
        bundleUpdates: Map<String, Triple<String, String, Long>> = emptyMap(),
        extraAssets: List<AssetRecord> = emptyList(),
        removeAssetPathsLower: Set<String> = emptySet(),
        assetDependUpdates: Map<String, IntArray> = emptyMap(),
        extraBundles: List<BundleRecord> = emptyList(),
        removeBundleNames: Set<String> = emptySet(),
    ): ByteArray {
        val rmBundles = removeBundleNames.map { it.lowercase() }.toSet()
        val extraBundleMap = LinkedHashMap<String, BundleRecord>()
        for (eb in extraBundles) {
            extraBundleMap[eb.name.lowercase()] = eb
        }

        // Build final bundle list & remap old bundle indices if any bundle is removed
        val finalBundles = ArrayList<BundleRecord>(manifest.bundles.size + extraBundleMap.size)
        val oldToNewIdx = IntArray(manifest.bundles.size) { -1 }
        val seenBundles = HashSet<String>(manifest.bundles.size + extraBundleMap.size)
        for (i in manifest.bundles.indices) {
            val b = manifest.bundles[i]
            val bl = b.name.lowercase()
            if (bl in rmBundles) continue
            val chosen = extraBundleMap[bl] ?: b
            oldToNewIdx[i] = finalBundles.size
            finalBundles.add(chosen)
            seenBundles.add(bl)
        }
        val newBundleIdxByName = HashMap<String, Int>(finalBundles.size + extraBundles.size)
        for (i in finalBundles.indices) {
            newBundleIdxByName[finalBundles[i].name.lowercase()] = i
        }
        for (eb in extraBundles) {
            val bl = eb.name.lowercase()
            if (bl !in seenBundles && bl !in rmBundles) {
                newBundleIdxByName[bl] = finalBundles.size
                finalBundles.add(eb)
                seenBundles.add(bl)
            }
        }
        val bundlesShifted = rmBundles.isNotEmpty()

        fun remapIdx(idx: Int): Int {
            if (!bundlesShifted) return idx
            return if (idx in oldToNewIdx.indices) oldToNewIdx[idx] else idx
        }

        val rmLower = removeAssetPathsLower.map { it.lowercase() }.toSet()
        val depUpdLower = HashMap<String, IntArray>(assetDependUpdates.size)
        for ((k, v) in assetDependUpdates) {
            depUpdLower[k.lowercase()] = v
        }
        val extraMap = LinkedHashMap<String, AssetRecord>()
        for (ea in extraAssets) {
            extraMap[ea.assetPath.lowercase()] = ea
        }

        val finalAssets = ArrayList<AssetRecord>(manifest.assetRecords.size + extraMap.size)
        val seenAssets = HashSet<String>(manifest.assetRecords.size + extraMap.size)
        for (ar in manifest.assetRecords) {
            val al = ar.assetPath.lowercase()
            if (al in rmLower) continue
            val fromExtra = extraMap[al]
            val chosen = if (fromExtra != null) {
                fromExtra
            } else {
                val newBid = remapIdx(ar.bundleId)
                if (newBid < 0) continue
                val newDeps = depUpdLower[al] ?: if (bundlesShifted) {
                    ar.dependIds.map { remapIdx(it) }.filter { it >= 0 }.toIntArray()
                } else {
                    ar.dependIds
                }
                if (newBid != ar.bundleId || newDeps !== ar.dependIds) {
                    ar.copy(bundleId = newBid, dependIds = newDeps)
                } else {
                    ar
                }
            }
            finalAssets.add(chosen)
            seenAssets.add(al)
        }
        for (ea in extraAssets) {
            val al = ea.assetPath.lowercase()
            if (al !in seenAssets && al !in rmLower) {
                finalAssets.add(ea)
                seenAssets.add(al)
            }
        }

        val out = java.io.ByteArrayOutputStream(manifest.assets.size * 64 + finalBundles.size * 80 + 256)
        val tmp4 = ByteArray(4)
        val tmp8 = ByteArray(8)
        val bb4 = ByteBuffer.wrap(tmp4).order(ByteOrder.LITTLE_ENDIAN)
        val bb8 = ByteBuffer.wrap(tmp8).order(ByteOrder.LITTLE_ENDIAN)

        fun wU8(v: Int) = out.write(v and 0xFF)
        fun wU16(v: Int) {
            out.write(v and 0xFF)
            out.write((v ushr 8) and 0xFF)
        }
        fun wI32(v: Int) {
            bb4.putInt(0, v)
            out.write(tmp4)
        }
        fun wI64(v: Long) {
            bb8.putLong(0, v)
            out.write(tmp8)
        }
        fun wStr(s: String) {
            val b = s.toByteArray(Charsets.UTF_8)
            wU16(b.size)
            if (b.isNotEmpty()) out.write(b)
        }
        fun wI32Array(arr: IntArray) {
            wU16(arr.size)
            for (v in arr) wI32(v)
        }

        wI32(MAGIC)
        wStr(manifest.fileVersion)
        wU8(if (manifest.enableAddressable) 1 else 0)
        wU8(if (manifest.locationToLower) 1 else 0)
        wU8(if (manifest.includeAssetGuid) 1 else 0)
        wI32(manifest.outputNameStyle)
        wStr(manifest.packageName)
        wStr(manifest.packageVersion)

        wI32(finalAssets.size)
        for (ar in finalAssets) {
            if (manifest.enableAddressable) wStr(ar.address)
            wStr(ar.assetPath)
            if (manifest.includeAssetGuid) wStr(ar.assetGuid)
            wI32(ar.bundleId)
            wI32Array(ar.dependIds)
        }

        wI32(finalBundles.size)
        for (b in finalBundles) {
            wStr(b.name)
            wI32(b.unityCrc)
            val upd = bundleUpdates[b.name]
            if (upd != null) {
                wStr(upd.first.lowercase())
                wStr(upd.second.lowercase())
                wI64(upd.third)
            } else {
                wStr(b.fhash)
                wStr(b.fcrc)
                wI64(b.fsize)
            }
            wU8(if (b.isRaw) 1 else 0)
            wU8(b.loadMethod)
            val refs = if (bundlesShifted) {
                b.refIds.map { remapIdx(it) }.filter { it >= 0 }.toIntArray()
            } else {
                b.refIds
            }
            wI32Array(refs)
        }

        return out.toByteArray()
    }

    fun computeMd5(data: ByteArray): String {
        val md = MessageDigest.getInstance("MD5")
        val digest = md.digest(data)
        return digest.joinToString("") { "%02x".format(it) }
    }

    /**
     * YooAsset FileCRC is standard CRC32 serialized as little-endian 4 bytes -> 8 lowercase hex chars.
     */
    fun computeYooCrc(data: ByteArray): String {
        val crc = CRC32()
        crc.update(data)
        val v = crc.value.toInt()
        val b = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(v).array()
        return b.joinToString("") { "%02x".format(it) }
    }

    /**
     * Build YooAsset 18-byte CacheBundleFiles/__info: uint16_le(8) + 8B ASCII fcrc + int64_le(fsize).
     */
    fun buildCacheInfoBytes(fcrc: String, fsize: Long): ByteArray {
        val fc = fcrc.lowercase().toByteArray(Charsets.US_ASCII)
        require(fc.size == 8) { "fcrc must be 8 chars" }
        val bb = ByteBuffer.allocate(2 + 8 + 8).order(ByteOrder.LITTLE_ENDIAN)
        bb.putShort(8.toShort())
        bb.put(fc)
        bb.putLong(fsize)
        return bb.array()
    }
}
