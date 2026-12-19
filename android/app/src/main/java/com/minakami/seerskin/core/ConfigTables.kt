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
    )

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

    private fun skipMoveGroup(data: ByteArray, startPos: Int, bb: ByteBuffer): Int {
        var pos = startPos
        val flag = data[pos++].toInt() and 0xFF
        if (flag == 0) return pos
        // AdvMove
        if ((data[pos++].toInt() and 0xFF) != 0) {
            val cnt = bb.getInt(pos); pos += 4 + cnt * 20
        }
        // Move
        if ((data[pos++].toInt() and 0xFF) != 0) {
            val cnt = bb.getInt(pos); pos += 4 + cnt * 16
        }
        // SpMove
        if ((data[pos++].toInt() and 0xFF) != 0) {
            val cnt = bb.getInt(pos); pos += 4 + cnt * 20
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
            pos = skipMoveGroup(raw, pos, bb)
            // FreeForbidden, Gender, HP, ID (4 * i32)
            val petId = bb.getInt(pos + 12)
            pos += 16
            // LearnableMoves
            pos = skipMoveGroup(raw, pos, bb)
            // Single Move: u8 flag + optional 4*i32
            pos += if ((raw[pos].toInt() and 0xFF) != 0) 17 else 1
            // PetClass, RealId
            val petClass = bb.getInt(pos)
            val realIdOff = pos + 4
            val realId = bb.getInt(realIdOff)
            pos += 8
            // ShowExtraMoves
            pos = skipMoveGroup(raw, pos, bb)
            // SpAtk, SpDef (2 * i32)
            pos += 8
            // SpExtraMoves
            pos = skipMoveGroup(raw, pos, bb)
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
}
