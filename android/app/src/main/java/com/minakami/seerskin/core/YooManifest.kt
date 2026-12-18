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
    ) {
        val assetByPath: Map<String, Int> = assets.toMap()
        val assetByLower: Map<String, Pair<String, Int>> =
            assets.associate { (p, id) -> p.lowercase() to (p to id) }
        val bundleByName: Map<String, BundleRecord> = bundles.associateBy { it.name }

        fun findAsset(assetPath: String): Pair<String, BundleRecord>? {
            assetByPath[assetPath]?.let { return assetPath to bundles[it] }
            assetByLower[assetPath.lowercase()]?.let { (orig, id) -> return orig to bundles[id] }
            return null
        }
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
        repeat(assetCount) {
            if (enableAddressable) r.str()
            val assetPath = r.str()
            if (includeAssetGuid) r.str()
            val bundleId = r.i32()
            r.i32Array() // dependIds
            assets.add(assetPath to bundleId)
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
