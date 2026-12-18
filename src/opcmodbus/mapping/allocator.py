"""Автоматическое размещение тегов в карте регистров и проверка карты."""

from __future__ import annotations

from dataclasses import dataclass

from .model import Area, TagMapping, register_count


def mapping_count(m: TagMapping) -> int:
    return register_count(m.datatype, m.length)


def _merge(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def find_free_slot(
    occupied: list[tuple[int, int]],
    count: int,
    size: int,
    alignment: int = 1,
    start: int = 0,
) -> int | None:
    """Первое свободное место для ``count`` регистров в области размером ``size``.

    ``occupied`` — список полуинтервалов [начало, конец). ``alignment`` — кратность
    адреса (1, 2, 4). Возвращает адрес или None, если места нет.
    """
    if count <= 0 or count > size:
        return None
    occ = _merge(occupied)
    cand = max(0, start)
    while cand + count <= size:
        if alignment > 1:
            cand = ((cand + alignment - 1) // alignment) * alignment
        if cand + count > size:
            return None
        blocked_until: int | None = None
        for a, b in occ:
            if a < cand + count and cand < b:
                blocked_until = b
                break
        if blocked_until is None:
            return cand
        cand = max(cand + 1, blocked_until)
    return None


def _alignment_for(m: TagMapping, align: bool) -> int:
    if not align:
        return 1
    count = mapping_count(m)
    return count if count in (2, 4) else 1


def auto_allocate(
    mappings: list[TagMapping],
    holding_size: int,
    input_size: int,
    *,
    repack: bool = False,
    align: bool = True,
    start: int = 0,
) -> list[TagMapping]:
    """Разместить теги без адресов (или все заново при ``repack=True``).

    Существующие корректные адреса сохраняются (кроме режима ``repack``).
    Выключенные теги не участвуют в размещении и не занимают адреса.
    """
    result = [m.model_copy(deep=True) for m in mappings]
    sizes = {Area.holding: holding_size, Area.input: input_size}

    for area in (Area.holding, Area.input):
        size = sizes[area]
        group = [m for m in result if m.area is area and m.enabled]
        occupied: list[tuple[int, int]] = []

        if repack:
            for m in group:
                m.address = None
        else:
            for m in group:
                if m.address is None:
                    continue
                count = mapping_count(m)
                if m.address >= 0 and m.address + count <= size:
                    occupied.append((m.address, m.address + count))

        for m in group:
            if m.address is not None:
                continue
            count = mapping_count(m)
            addr = find_free_slot(occupied, count, size, _alignment_for(m, align), start)
            if addr is None:
                continue  # оставляем без адреса — validate_mappings сообщит
            m.address = addr
            occupied.append((addr, addr + count))

    return result


@dataclass
class MapIssue:
    level: str  # "error" | "warning"
    message: str
    mapping_id: str | None = None
    field: str | None = None

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "message": self.message,
            "mapping_id": self.mapping_id,
            "field": self.field,
        }


def validate_mappings(
    mappings: list[TagMapping], holding_size: int, input_size: int
) -> list[MapIssue]:
    """Проверить карту: незаполненные адреса, выход за границы, пересечения."""
    sizes = {Area.holding: holding_size, Area.input: input_size}
    issues: list[MapIssue] = []
    active = [m for m in mappings if m.enabled]

    for m in active:
        count = mapping_count(m)
        if m.address is None:
            issues.append(
                MapIssue("warning", f"«{m.title}»: адрес не назначен", m.id, "address")
            )
            continue
        size = sizes[m.area]
        if m.address + count > size:
            issues.append(
                MapIssue(
                    "error",
                    f"«{m.title}»: {count} рег. с адреса {m.address} выходят за границу "
                    f"области {m.area.value} (размер {size})",
                    m.id,
                    "address",
                )
            )

    for i, a in enumerate(active):
        if a.address is None:
            continue
        ca = mapping_count(a)
        for b in active[i + 1 :]:
            if b.address is None or b.area is not a.area:
                continue
            cb = mapping_count(b)
            if a.address < b.address + cb and b.address < a.address + ca:
                issues.append(
                    MapIssue(
                        "error",
                        f"Пересечение адресов в {a.area.value}: «{a.title}» "
                        f"[{a.address}..{a.address + ca - 1}] и «{b.title}» "
                        f"[{b.address}..{b.address + cb - 1}]",
                        a.id,
                        "address",
                    )
                )
                issues.append(
                    MapIssue(
                        "error",
                        f"Пересечение адресов в {a.area.value}: «{b.title}» "
                        f"[{b.address}..{b.address + cb - 1}] и «{a.title}» "
                        f"[{a.address}..{a.address + ca - 1}]",
                        b.id,
                        "address",
                    )
                )

    issues.sort(key=lambda it: 0 if it.level == "error" else 1)
    return issues
