package com.minakami.seerskin.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Pure-Kotlin parser & in-place patcher for ConfigPackage/monsters.bytes & pet_skin_poly.bytes.
 * Exact 1:1 port of seer_skin_studio/core/config_tables.py.
 */
object ConfigTables {

    data class MonsterEntry(
        val petId: Int,
        val name: String,
        val petClass: Int,
        val typeId: Int,
        val realId: Int,
        val transform: Int,
        val realIdOff: Int,
        val transformOff: Int,
        val learnMoves: List<Int> = emptyList(),
        val extraMoves: List<Int> = emptyList(),
    )

    data class MoveInfo(
        val id: Int,
        val name: String,
        val category: Int, // 1=物攻, 2=特攻, 4=属性
        val power: Int,
        val typeId: Int,
    ) {
        val categoryLabel: String
            get() = when (category) {
                1 -> "物攻"
                2 -> "特攻"
                4 -> "属性"
                else -> "其他"
            }
    }

    data class PolyEntry(
        val idx: Int,
        val recId: Int,
        val monId: Int,
        val replaceId: String,
        val extra: Int,
    )

    data class ParsedPoly(
        val headerPrefix: ByteArray,
        val flag: Byte,
        val entries: List<PolyEntry>,
    )

    private fun readMoveGroup(data: ByteArray, startPos: Int, bb: ByteBuffer, outIds: MutableList<Int>?): Int {
        var pos = startPos
        val flag = data[pos++].toInt() and 0xFF
        if (flag == 0) return pos
        // AdvMove (5 * i32 = 20B, ID at offset 0)
        if ((data[pos++].toInt() and 0xFF) != 0) {
            val cnt = bb.getInt(pos); pos += 4
            for (k in 0 until cnt) {
                if (outIds != null) {
                    val mid = bb.getInt(pos)
                    if (mid > 0) outIds.add(mid)
                }
                pos += 20
            }
        }
        // Move (4 * i32 = 16B, ID at offset 0)
        if ((data[pos++].toInt() and 0xFF) != 0) {
            val cnt = bb.getInt(pos); pos += 4
            for (k in 0 until cnt) {
                if (outIds != null) {
                    val mid = bb.getInt(pos)
                    if (mid > 0) outIds.add(mid)
                }
                pos += 16
            }
        }
        // SpMove (5 * i32 = 20B, ID at offset 0)
        if ((data[pos++].toInt() and 0xFF) != 0) {
            val cnt = bb.getInt(pos); pos += 4
            for (k in 0 until cnt) {
                if (outIds != null) {
                    val mid = bb.getInt(pos)
                    if (mid > 0) outIds.add(mid)
                }
                pos += 20
            }
        }
        return pos
    }

    fun parseMonstersTextAssetRaw(raw: ByteArray): Map<Int, MonsterEntry> {
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        val nameLen = bb.getInt(0)
        var pos = (4 + nameLen + 3) and 3.inv()
        val scriptLen = bb.getInt(pos)
        pos += 4
        val scriptEnd = pos + scriptLen

        // m_Script header: u8 flag1, u8 flag2, i32 total
        val total = bb.getInt(pos + 2)
        pos += 6

        val byId = LinkedHashMap<Int, MonsterEntry>(total)
        for (i in 0 until total) {
            // Atk, CharacterAttrParam, Combo, Def (4 * i32)
            pos += 16
            // DefName (u16 len + UTF-8)
            val dLen = bb.getShort(pos).toInt() and 0xFFFF
            pos += 2
            val name = String(raw, pos, dLen, Charsets.UTF_8)
            pos += dLen
            // EvolvFlag, EvolvesTo, EvolvingLv (3 * i32)
            pos += 12
            // ExtraMoves
            val extraIds = ArrayList<Int>()
            val learnIds = ArrayList<Int>()
            pos = readMoveGroup(raw, pos, bb, extraIds)
            // FreeForbidden, Gender, HP, ID (4 * i32)
            val petId = bb.getInt(pos + 12)
            pos += 16
            // LearnableMoves
            pos = readMoveGroup(raw, pos, bb, learnIds)
            // Single Move: u8 flag + optional 4*i32
            if ((raw[pos].toInt() and 0xFF) != 0) {
                val singleId = bb.getInt(pos + 1)
                if (singleId > 0) learnIds.add(singleId)
                pos += 17
            } else {
                pos += 1
            }
            // PetClass, RealId
            val petClass = bb.getInt(pos)
            val realIdOff = pos + 4
            val realId = bb.getInt(realIdOff)
            pos += 8
            // ShowExtraMoves
            pos = readMoveGroup(raw, pos, bb, extraIds)
            // SpAtk, SpDef (2 * i32)
            pos += 8
            // SpExtraMoves
            pos = readMoveGroup(raw, pos, bb, extraIds)
            // Spd, Support, Transform, Type, Vip, isFlyPet, isRidePet (7 * i32)
            val transformOff = pos + 8
            val transform = bb.getInt(transformOff)
            val typeId = bb.getInt(pos + 12)
            pos += 28

            byId[petId] = MonsterEntry(
                petId = petId,
                name = name,
                petClass = petClass,
                typeId = typeId,
                realId = realId,
                transform = transform,
                realIdOff = realIdOff,
                transformOff = transformOff,
                learnMoves = learnIds,
                extraMoves = extraIds,
            )
        }
        require(pos == scriptEnd) {
            "monsters.bytes alignment check failed: cursor=$pos != scriptEnd=$scriptEnd"
        }
        return byId
    }

    fun patchMonstersTextAssetRaw(
        raw: ByteArray,
        edits: Map<Int, Pair<Int?, Int?>>,
    ): ByteArray {
        val byId = parseMonstersTextAssetRaw(raw)
        val out = raw.copyOf()
        val bb = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        for ((pid, ch) in edits) {
            val e = byId[pid] ?: throw IllegalArgumentException("未在 monsters.bytes 中找到精灵 #$pid")
            ch.first?.let { bb.putInt(e.realIdOff, it) }
            ch.second?.let { bb.putInt(e.transformOff, it) }
        }
        return out
    }

    fun parsePolyTextAssetRaw(raw: ByteArray): ParsedPoly {
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        val nameLen = bb.getInt(0)
        var pos = (4 + nameLen + 3) and 3.inv()
        val headerPrefix = raw.copyOfRange(0, pos)
        val scriptLen = bb.getInt(pos)
        pos += 4
        val scriptEnd = pos + scriptLen

        val flag = raw[pos]
        val cnt = bb.getInt(pos + 1)
        pos += 5

        val entries = ArrayList<PolyEntry>(cnt)
        for (i in 0 until cnt) {
            val recId = bb.getInt(pos)
            val monId = bb.getInt(pos + 4)
            pos += 8
            val sLen = bb.getShort(pos).toInt() and 0xFFFF
            pos += 2
            val value = String(raw, pos, sLen, Charsets.UTF_8)
            pos += sLen
            val extra = bb.getInt(pos)
            pos += 4
            entries.add(
                PolyEntry(
                    idx = i + 1,
                    recId = recId,
                    monId = monId,
                    replaceId = value,
                    extra = extra,
                )
            )
        }
        require(pos == scriptEnd) {
            "pet_skin_poly alignment check failed: cursor=$pos != scriptEnd=$scriptEnd"
        }
        return ParsedPoly(headerPrefix, flag, entries)
    }

    fun patchPolyTextAssetRaw(raw: ByteArray, idxToReplace: Map<Int, String>): ByteArray {
        val parsed = parsePolyTextAssetRaw(raw)
        val body = ByteArrayOutputStream()
        val tmp = ByteArray(8)
        val bb = ByteBuffer.wrap(tmp).order(ByteOrder.LITTLE_ENDIAN)

        body.write(parsed.flag.toInt() and 0xFF)
        bb.putInt(0, parsed.entries.size)
        body.write(tmp, 0, 4)
        for (e in parsed.entries) {
            val newVal = (idxToReplace[e.idx] ?: e.replaceId).toByteArray(Charsets.UTF_8)
            bb.putInt(0, e.recId)
            bb.putInt(4, e.monId)
            body.write(tmp, 0, 8)
            body.write(newVal.size and 0xFF)
            body.write((newVal.size ushr 8) and 0xFF)
            if (newVal.isNotEmpty()) body.write(newVal)
            bb.putInt(0, e.extra)
            body.write(tmp, 0, 4)
        }

        val bodyBytes = body.toByteArray()
        val out = ByteArrayOutputStream(parsed.headerPrefix.size + 4 + bodyBytes.size + 4)
        out.write(parsed.headerPrefix)
        bb.putInt(0, bodyBytes.size)
        out.write(tmp, 0, 4)
        out.write(bodyBytes)
        val pad = (4 - (out.size() and 3)) and 3
        repeat(pad) { out.write(0) }
        return out.toByteArray()
    }

    fun extractTextAssetScript(raw: ByteArray): Pair<String, ByteArray> {
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        val nlen = bb.getInt(0)
        val name = if (nlen in 1..(raw.size - 4)) String(raw, 4, nlen, Charsets.UTF_8) else ""
        val pos = (4 + nlen + 3) and 3.inv()
        val slen = bb.getInt(pos)
        val body = raw.copyOfRange(pos + 4, (pos + 4 + slen).coerceAtMost(raw.size))
        return name to body
    }

    /**
     * Parse ConfigPackage/moves.bytes m_Script payload into {skillId -> MoveInfo}.
     */
    fun parseMovesScript(data: ByteArray): Map<Int, MoveInfo> {
        if (data.size < 7 || data[0].toInt() == 0 || data[1].toInt() == 0 || data[2].toInt() == 0) {
            return emptyMap()
        }
        val bb = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        var pos = 3
        val cnt = bb.getInt(pos)
        pos += 4
        val out = LinkedHashMap<Int, MoveInfo>(cnt.coerceAtLeast(16))
        for (i in 0 until cnt) {
            if (pos + 20 > data.size) break
            val category = bb.getInt(pos + 12)
            pos += 20
            // FriendSideEffect
            if ((data[pos++].toInt() and 0xFF) != 0) {
                val n = bb.getInt(pos); pos += 4 + n * 4
            }
            // FriendSideEffectArg
            if ((data[pos++].toInt() and 0xFF) != 0) {
                val n = bb.getInt(pos); pos += 4 + n * 4
            }
            val mid = bb.getInt(pos)
            pos += 16
            val nlen = bb.getShort(pos).toInt() and 0xFFFF
            pos += 2
            val name = String(data, pos, nlen, Charsets.UTF_8)
            pos += nlen
            val power = bb.getInt(pos)
            pos += 8
            // SideEffect
            if ((data[pos++].toInt() and 0xFF) != 0) {
                val n = bb.getInt(pos); pos += 4 + n * 4
            }
            // SideEffectArg
            if ((data[pos++].toInt() and 0xFF) != 0) {
                val n = bb.getInt(pos); pos += 4 + n * 4
            }
            val typeId = bb.getInt(pos + 4)
            pos += 8
            val ilen = bb.getShort(pos).toInt() and 0xFFFF
            pos += 2 + ilen + 4 // info + ordinary
            out[mid] = MoveInfo(id = mid, name = name, category = category, power = power, typeId = typeId)
        }
        return out
    }

    /**
     * Parse ConfigPackage/hide_moves.bytes m_Script payload into {petId -> [fifthSkillIds]}.
     */
    fun parseHideMovesScript(data: ByteArray): Map<Int, List<Int>> {
        if (data.size < 6 || data[0].toInt() == 0 || data[1].toInt() == 0) return emptyMap()
        val bb = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        var pos = 2
        val cnt = bb.getInt(pos)
        pos += 4
        val byPet = HashMap<Int, MutableList<Int>>()
        for (i in 0 until cnt) {
            if (pos + 8 > data.size) break
            val mid = bb.getInt(pos); pos += 4
            val l1 = bb.getShort(pos).toInt() and 0xFFFF; pos += 2 + l1
            val l2 = bb.getShort(pos).toInt() and 0xFFFF; pos += 2 + l2
            val pid = bb.getInt(pos); pos += 4
            if (pid > 0 && mid > 0) {
                byPet.getOrPut(pid) { ArrayList() }.add(mid)
            }
        }
        return byPet
    }

    /**
     * Parse ConfigPackage/pet_skin.bytes m_Script payload -> (skinPid(1400000+id) -> monId, skinPid -> name).
     */
    fun parsePetSkinScript(data: ByteArray): Pair<Map<Int, Int>, Map<Int, String>> {
        val skinToMon = HashMap<Int, Int>()
        val skinNames = HashMap<Int, String>()
        if (data.size < 6) return skinToMon to skinNames
        val bb = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        var pos = 2
        val cnt = bb.getInt(pos)
        pos += 4
        for (i in 0 until cnt) {
            if (pos + 4 > data.size) break
            val s1 = bb.getShort(pos).toInt() and 0xFFFF; pos += 2 + s1
            if (pos + 2 > data.size) break
            val s2 = bb.getShort(pos).toInt() and 0xFFFF; pos += 2 + s2
            if (pos + 14 > data.size) break
            val sid = bb.getInt(pos)
            val monId = bb.getInt(pos + 8)
            pos += 12
            val nlen = bb.getShort(pos).toInt() and 0xFFFF
            pos += 2
            if (pos + nlen + 29 > data.size) break
            val name = String(data, pos, nlen, Charsets.UTF_8)
            pos += nlen + 1 + 28
            if (sid > 0 && monId > 0) {
                val spid = 1400000 + sid
                skinToMon[spid] = monId
                if (name.isNotEmpty()) skinNames[spid] = name
            }
        }
        return skinToMon to skinNames
    }
}
