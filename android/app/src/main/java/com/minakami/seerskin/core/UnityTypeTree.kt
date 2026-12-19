package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Pure-Kotlin Unity 2022.3 (SerializedFile v22, little-endian) generic TypeTree reader & writer.
 * Faithfully mirrors UnityPy's TypeTreeNode.parse_blob & TypeTreeHelper.read_value / write_value.
 */
object UnityTypeTree {

    private const val K_ALIGN_BYTES = 0x4000

    class Node(
        val version: Int,
        val level: Int,
        val typeFlags: Int,
        val type: String,
        val name: String,
        val byteSize: Int,
        val index: Int,
        val metaFlag: Int,
        val refTypeHash: Long,
        val children: MutableList<Node> = ArrayList(),
    )

    class ParsedTypeInfo(
        val classId: Int,
        val typeId: Int,
        val rootNode: Node?,
    )

    /**
     * Exact 114-entry Unity CommonString table (matches UnityPy.helpers.Tpk.get_common_strings).
     */
    private val COMMON_STRINGS: Map<Int, String> = mapOf(
        0 to "AABB",
        5 to "AnimationClip",
        19 to "AnimationCurve",
        34 to "AnimationState",
        49 to "Array",
        55 to "Base",
        60 to "BitField",
        69 to "bitset",
        76 to "bool",
        81 to "char",
        86 to "ColorRGBA",
        96 to "Component",
        106 to "data",
        111 to "deque",
        117 to "double",
        124 to "dynamic_array",
        138 to "FastPropertyName",
        155 to "first",
        161 to "float",
        167 to "Font",
        172 to "GameObject",
        183 to "Generic Mono",
        196 to "GradientNEW",
        208 to "GUID",
        213 to "GUIStyle",
        222 to "int",
        226 to "list",
        231 to "long long",
        241 to "map",
        245 to "Matrix4x4f",
        256 to "MdFour",
        263 to "MonoBehaviour",
        277 to "MonoScript",
        288 to "m_ByteSize",
        299 to "m_Curve",
        307 to "m_EditorClassIdentifier",
        331 to "m_EditorHideFlags",
        349 to "m_Enabled",
        359 to "m_ExtensionPtr",
        374 to "m_GameObject",
        387 to "m_Index",
        395 to "m_IsArray",
        405 to "m_IsStatic",
        416 to "m_MetaFlag",
        427 to "m_Name",
        434 to "m_ObjectHideFlags",
        452 to "m_PrefabInternal",
        469 to "m_PrefabParentObject",
        490 to "m_Script",
        499 to "m_StaticEditorFlags",
        519 to "m_Type",
        526 to "m_Version",
        536 to "Object",
        543 to "pair",
        548 to "PPtr<Component>",
        564 to "PPtr<GameObject>",
        581 to "PPtr<Material>",
        596 to "PPtr<MonoBehaviour>",
        616 to "PPtr<MonoScript>",
        633 to "PPtr<Object>",
        646 to "PPtr<Prefab>",
        659 to "PPtr<Sprite>",
        672 to "PPtr<TextAsset>",
        688 to "PPtr<Texture>",
        702 to "PPtr<Texture2D>",
        718 to "PPtr<Transform>",
        734 to "Prefab",
        741 to "Quaternionf",
        753 to "Rectf",
        759 to "RectInt",
        767 to "RectOffset",
        778 to "second",
        785 to "set",
        789 to "short",
        795 to "size",
        800 to "SInt16",
        807 to "SInt32",
        814 to "SInt64",
        821 to "SInt8",
        827 to "staticvector",
        840 to "string",
        847 to "TextAsset",
        857 to "TextMesh",
        866 to "Texture",
        874 to "Texture2D",
        884 to "Transform",
        894 to "TypelessData",
        907 to "UInt16",
        914 to "UInt32",
        921 to "UInt64",
        928 to "UInt8",
        934 to "unsigned int",
        947 to "unsigned long long",
        966 to "unsigned short",
        981 to "vector",
        988 to "Vector2f",
        997 to "Vector3f",
        1006 to "Vector4f",
        1015 to "m_ScriptingClassIdentifier",
        1042 to "Gradient",
        1051 to "Type*",
        1057 to "int2_storage",
        1070 to "int3_storage",
        1083 to "BoundsInt",
        1093 to "m_CorrespondingSourceObject",
        1121 to "m_PrefabInstance",
        1138 to "m_PrefabAsset",
        1152 to "FileSize",
        1161 to "Hash128",
        1169 to "RenderingLayerMask",
        1188 to "fixed_array",
        1200 to "EntityId",
        1209 to "LoadableObjectId",
        1226 to "LoadableSceneId",
    )

    /**
     * Parse the `types` TypeTree blob table directly from a SerializedFile v22 raw buffer.
     * Returns a list indexed by `SfObject.typeId`.
     */
    fun parseTypesFromSerializedFile(raw: ByteArray): List<ParsedTypeInfo> {
        val hdrBe = ByteBuffer.wrap(raw).order(ByteOrder.BIG_ENDIAN)
        val ver = hdrBe.getInt(8)
        require(ver == 22) { "仅支持 Unity 2022 SerializedFile v22，实际版本=$ver" }
        val le = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)

        var pos = 48
        while (raw[pos] != 0.toByte()) pos++
        pos++ // NUL
        pos += 4 // targetPlatform
        val enableTypeTree = (raw[pos++].toInt() and 0xFF) != 0
        val typeCount = le.getInt(pos); pos += 4

        val result = ArrayList<ParsedTypeInfo>(typeCount)
        for (ti in 0 until typeCount) {
            val classId = le.getInt(pos); pos += 4
            pos += 1 // isStripped
            pos += 2 // scriptTypeIndex
            if (classId == 114) pos += 16 // scriptId
            pos += 16 // oldTypeHash
            var root: Node? = null
            if (enableTypeTree) {
                val nodeCount = le.getInt(pos); pos += 4
                val strBufSize = le.getInt(pos); pos += 4
                val nodesStart = pos
                val strBufStart = nodesStart + nodeCount * 32
                val depStart = strBufStart + strBufSize
                root = parseBlobNodes(raw, le, nodesStart, nodeCount, strBufStart, strBufSize)
                pos = depStart
                val depCount = le.getInt(pos); pos += 4
                pos += depCount * 4
            }
            result.add(ParsedTypeInfo(classId, ti, root))
        }
        return result
    }

    private fun readBlobString(raw: ByteArray, strBufStart: Int, strBufSize: Int, value: Int): String {
        val isOffset = (value and 0x80000000.toInt()) == 0
        if (isOffset) {
            val start = strBufStart + value
            var end = start
            val limit = strBufStart + strBufSize
            while (end < limit && raw[end] != 0.toByte()) end++
            return String(raw, start, end - start, Charsets.UTF_8)
        }
        val offset = value and 0x7FFFFFFF
        return COMMON_STRINGS[offset] ?: offset.toString()
    }

    private fun parseBlobNodes(
        raw: ByteArray,
        le: ByteBuffer,
        nodesStart: Int,
        nodeCount: Int,
        strBufStart: Int,
        strBufSize: Int,
    ): Node? {
        if (nodeCount <= 0) return null
        val fakeRoot = Node(0, -1, 0, "", "", 0, 0, 0, 0L)
        val stack = ArrayDeque<Node>()
        stack.addLast(fakeRoot)
        var parent = fakeRoot
        var prev = fakeRoot

        for (i in 0 until nodeCount) {
            val o = nodesStart + i * 32
            val nVer = le.getShort(o).toInt()
            val nLevel = raw[o + 2].toInt() and 0xFF
            val nTypeFlags = raw[o + 3].toInt() and 0xFF
            val typeStrOff = le.getInt(o + 4)
            val nameStrOff = le.getInt(o + 8)
            val byteSize = le.getInt(o + 12)
            val index = le.getInt(o + 16)
            val metaFlag = le.getInt(o + 20)
            val refTypeHash = le.getLong(o + 24)
            val node = Node(
                version = nVer,
                level = nLevel,
                typeFlags = nTypeFlags,
                type = readBlobString(raw, strBufStart, strBufSize, typeStrOff),
                name = readBlobString(raw, strBufStart, strBufSize, nameStrOff),
                byteSize = byteSize,
                index = index,
                metaFlag = metaFlag,
                refTypeHash = refTypeHash,
            )
            if (node.level > prev.level) {
                stack.addLast(parent)
                parent = prev
            } else if (node.level < prev.level) {
                while (node.level <= parent.level) {
                    parent = stack.removeLast()
                }
            }
            parent.children.add(node)
            prev = node
        }
        return fakeRoot.children.firstOrNull()
    }

    // ------------------------------------------------------------------
    // Reader
    // ------------------------------------------------------------------
    private class Reader(private val buf: ByteArray) {
        var pos: Int = 0
        private val bb = ByteBuffer.wrap(buf).order(ByteOrder.LITTLE_ENDIAN)

        fun align4() {
            pos = (pos + 3) and 3.inv()
        }

        fun i8(): Byte = buf[pos++]
        fun u8(): Int = buf[pos++].toInt() and 0xFF
        fun bool(): Boolean = buf[pos++].toInt() != 0
        fun i16(): Short {
            val v = bb.getShort(pos); pos += 2; return v
        }
        fun u16(): Int {
            val v = bb.getShort(pos).toInt() and 0xFFFF; pos += 2; return v
        }
        fun i32(): Int {
            val v = bb.getInt(pos); pos += 4; return v
        }
        fun i64(): Long {
            val v = bb.getLong(pos); pos += 8; return v
        }
        fun f32(): Float {
            val v = bb.getFloat(pos); pos += 4; return v
        }
        fun f64(): Double {
            val v = bb.getDouble(pos); pos += 8; return v
        }
        fun byteArray(): ByteArray {
            val len = i32()
            require(len >= 0 && pos + len <= buf.size) { "TypelessData length out of range: $len" }
            val out = buf.copyOfRange(pos, pos + len)
            pos += len
            return out
        }
        fun alignedString(): String {
            val len = i32()
            require(len >= 0 && pos + len <= buf.size) { "String length out of range: $len" }
            val s = String(buf, pos, len, Charsets.UTF_8)
            pos += len
            align4()
            return s
        }
    }

    @Suppress("UNCHECKED_CAST")
    fun readObject(rootNode: Node, objBytes: ByteArray): MutableMap<String, Any?> {
        val r = Reader(objBytes)
        val res = readValue(rootNode, r) as MutableMap<String, Any?>
        require(r.pos == objBytes.size) {
            "TypeTree read size mismatch for ${rootNode.type}: read=${r.pos} != actual=${objBytes.size}"
        }
        return res
    }

    private fun readValue(node: Node, r: Reader): Any? {
        var align = (node.metaFlag and K_ALIGN_BYTES) != 0
        val value: Any? = when (node.type) {
            "SInt8" -> r.i8()
            "UInt8", "char" -> r.u8()
            "short", "SInt16" -> r.i16()
            "unsigned short", "UInt16" -> r.u16()
            "int", "SInt32", "unsigned int", "UInt32", "Type*" -> r.i32()
            "long long", "SInt64", "unsigned long long", "UInt64", "FileSize" -> r.i64()
            "float" -> r.f32()
            "double" -> r.f64()
            "bool" -> r.bool()
            "string" -> r.alignedString()
            "TypelessData" -> r.byteArray()
            "pair" -> {
                val a = readValue(node.children[0], r)
                val b = readValue(node.children[1], r)
                mutableListOf(a, b)
            }
            else -> {
                if (node.children.isNotEmpty() && node.children[0].type == "Array") {
                    val arrNode = node.children[0]
                    if ((arrNode.metaFlag and K_ALIGN_BYTES) != 0) align = true
                    val size = r.i32()
                    require(size >= 0) { "Negative array length in TypeTree: ${node.name}" }
                    val subtype = arrNode.children[1]
                    if ((subtype.metaFlag and K_ALIGN_BYTES) != 0) {
                        readValueArray(subtype, r, size)
                    } else {
                        val list = ArrayList<Any?>(size)
                        repeat(size) { list.add(readValue(subtype, r)) }
                        list
                    }
                } else {
                    val map = LinkedHashMap<String, Any?>(node.children.size)
                    for (child in node.children) {
                        map[child.name] = readValue(child, r)
                    }
                    map
                }
            }
        }
        if (align) r.align4()
        return value
    }

    private fun readValueArray(node: Node, r: Reader, size: Int): Any {
        var align = (node.metaFlag and K_ALIGN_BYTES) != 0
        val value: Any = when (node.type) {
            "SInt8" -> {
                val a = ByteArray(size)
                for (i in 0 until size) a[i] = r.i8()
                a
            }
            "UInt8", "char" -> {
                val a = IntArray(size)
                for (i in 0 until size) a[i] = r.u8()
                a
            }
            "short", "SInt16" -> {
                val a = ShortArray(size)
                for (i in 0 until size) a[i] = r.i16()
                a
            }
            "unsigned short", "UInt16" -> {
                val a = IntArray(size)
                for (i in 0 until size) a[i] = r.u16()
                a
            }
            "int", "SInt32", "unsigned int", "UInt32", "Type*" -> {
                val a = IntArray(size)
                for (i in 0 until size) a[i] = r.i32()
                a
            }
            "long long", "SInt64", "unsigned long long", "UInt64", "FileSize" -> {
                val a = LongArray(size)
                for (i in 0 until size) a[i] = r.i64()
                a
            }
            "float" -> {
                val a = FloatArray(size)
                for (i in 0 until size) a[i] = r.f32()
                a
            }
            "double" -> {
                val a = DoubleArray(size)
                for (i in 0 until size) a[i] = r.f64()
                a
            }
            "bool" -> {
                val a = BooleanArray(size)
                for (i in 0 until size) a[i] = r.bool()
                a
            }
            "string" -> {
                val l = ArrayList<String>(size)
                repeat(size) { l.add(r.alignedString()) }
                l
            }
            "TypelessData" -> {
                val l = ArrayList<ByteArray>(size)
                repeat(size) { l.add(r.byteArray()) }
                l
            }
            "pair" -> {
                val kNode = node.children[0]
                val vNode = node.children[1]
                val l = ArrayList<MutableList<Any?>>(size)
                repeat(size) {
                    val a = readValue(kNode, r)
                    val b = readValue(vNode, r)
                    l.add(mutableListOf(a, b))
                }
                l
            }
            else -> {
                if (node.children.isNotEmpty() && node.children[0].type == "Array") {
                    val arrNode = node.children[0]
                    if ((arrNode.metaFlag and K_ALIGN_BYTES) != 0) align = true
                    val subtype = arrNode.children[1]
                    val l = ArrayList<Any?>(size)
                    repeat(size) {
                        val subSz = r.i32()
                        if ((subtype.metaFlag and K_ALIGN_BYTES) != 0) {
                            l.add(readValueArray(subtype, r, subSz))
                        } else {
                            val inner = ArrayList<Any?>(subSz)
                            repeat(subSz) { inner.add(readValue(subtype, r)) }
                            l.add(inner)
                        }
                    }
                    l
                } else {
                    val l = ArrayList<MutableMap<String, Any?>>(size)
                    repeat(size) {
                        val m = LinkedHashMap<String, Any?>(node.children.size)
                        for (child in node.children) {
                            m[child.name] = readValue(child, r)
                        }
                        l.add(m)
                    }
                    l
                }
            }
        }
        if (align) r.align4()
        return value
    }

    // ------------------------------------------------------------------
    // Writer
    // ------------------------------------------------------------------
    private class Writer(initialCap: Int = 256) {
        val out = ByteArrayOutputStream(initialCap)
        private val tmp = ByteArray(8)
        private val bb = ByteBuffer.wrap(tmp).order(ByteOrder.LITTLE_ENDIAN)

        fun align4() {
            val pad = (4 - (out.size() and 3)) and 3
            repeat(pad) { out.write(0) }
        }

        fun i8(v: Int) = out.write(v and 0xFF)
        fun bool(v: Boolean) = out.write(if (v) 1 else 0)
        fun i16(v: Int) {
            bb.putShort(0, v.toShort())
            out.write(tmp, 0, 2)
        }
        fun i32(v: Int) {
            bb.putInt(0, v)
            out.write(tmp, 0, 4)
        }
        fun i64(v: Long) {
            bb.putLong(0, v)
            out.write(tmp, 0, 8)
        }
        fun f32(v: Float) {
            bb.putFloat(0, v)
            out.write(tmp, 0, 4)
        }
        fun f64(v: Double) {
            bb.putDouble(0, v)
            out.write(tmp, 0, 8)
        }
        fun byteArray(b: ByteArray) {
            i32(b.size)
            if (b.isNotEmpty()) out.write(b)
        }
        fun alignedString(s: String) {
            val b = s.toByteArray(Charsets.UTF_8)
            i32(b.size)
            if (b.isNotEmpty()) out.write(b)
            align4()
        }
    }

    fun writeObject(rootNode: Node, value: Map<String, Any?>): ByteArray {
        val w = Writer()
        writeValue(rootNode, value, w)
        return w.out.toByteArray()
    }

    @Suppress("UNCHECKED_CAST")
    private fun writeValue(node: Node, value: Any?, w: Writer) {
        var align = (node.metaFlag and K_ALIGN_BYTES) != 0
        when (node.type) {
            "SInt8" -> w.i8((value as Number).toInt())
            "UInt8", "char" -> w.i8((value as Number).toInt())
            "short", "SInt16" -> w.i16((value as Number).toInt())
            "unsigned short", "UInt16" -> w.i16((value as Number).toInt())
            "int", "SInt32", "unsigned int", "UInt32", "Type*" -> w.i32((value as Number).toInt())
            "long long", "SInt64", "unsigned long long", "UInt64", "FileSize" -> w.i64((value as Number).toLong())
            "float" -> w.f32((value as Number).toFloat())
            "double" -> w.f64((value as Number).toDouble())
            "bool" -> w.bool(value as Boolean)
            "string" -> w.alignedString(value as String)
            "TypelessData" -> w.byteArray(value as ByteArray)
            "pair" -> {
                val p = value as List<Any?>
                writeValue(node.children[0], p[0], w)
                writeValue(node.children[1], p[1], w)
            }
            else -> {
                if (node.children.isNotEmpty() && node.children[0].type == "Array") {
                    val arrNode = node.children[0]
                    if ((arrNode.metaFlag and K_ALIGN_BYTES) != 0) align = true
                    val subtype = arrNode.children[1]
                    when (value) {
                        is ByteArray -> {
                            w.i32(value.size)
                            for (v in value) w.i8(v.toInt())
                        }
                        is ShortArray -> {
                            w.i32(value.size)
                            for (v in value) w.i16(v.toInt())
                        }
                        is IntArray -> {
                            w.i32(value.size)
                            when (subtype.type) {
                                "UInt8", "char" -> for (v in value) w.i8(v)
                                "unsigned short", "UInt16" -> for (v in value) w.i16(v)
                                else -> for (v in value) w.i32(v)
                            }
                        }
                        is LongArray -> {
                            w.i32(value.size)
                            for (v in value) w.i64(v)
                        }
                        is FloatArray -> {
                            w.i32(value.size)
                            for (v in value) w.f32(v)
                        }
                        is DoubleArray -> {
                            w.i32(value.size)
                            for (v in value) w.f64(v)
                        }
                        is BooleanArray -> {
                            w.i32(value.size)
                            for (v in value) w.bool(v)
                        }
                        is List<*> -> {
                            w.i32(value.size)
                            for (item in value) writeValue(subtype, item, w)
                        }
                        else -> throw IllegalArgumentException("Unsupported array value type for ${node.name}: ${value?.javaClass}")
                    }
                } else {
                    val map = value as Map<String, Any?>
                    for (child in node.children) {
                        writeValue(child, map[child.name], w)
                    }
                }
            }
        }
        if (align) w.align4()
    }
}
