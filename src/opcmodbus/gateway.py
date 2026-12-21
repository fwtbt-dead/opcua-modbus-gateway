"""Шлюз верхнего уровня: конфигурация, движок и рассылка событий для веб-интерфейса."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import AppConfig, ConfigStore, default_config_path, default_data_dir
from .engine import BridgeEngine
from .mapping.allocator import mapping_count, validate_mappings
from .mapping.model import Area

log = logging.getLogger(__name__)


def map_payload(cfg: AppConfig) -> dict:
    """Карта регистров для API: записи, замечания и занятость областей."""
    issues = validate_mappings(cfg.register_map, cfg.slave.holding_size, cfg.slave.input_size)
    stats: dict[str, dict] = {}
    for area in (Area.holding, Area.input):
        size = cfg.slave.holding_size if area is Area.holding else cfg.slave.input_size
        used = 0
        highest = 0
        tags = 0
        for m in cfg.register_map:
            if m.area is not area or not m.enabled or m.address is None:
                continue
            count = mapping_count(m)
            used += count
            tags += 1
            if m.address + count <= size:
                highest = max(highest, m.address + count)
        stats[area.value] = {
            "size": size,
            "used": used,
            "free": max(0, size - used),
            "highest": highest,
            "tags": tags,
        }
    return {
        "mappings": [m.model_dump(mode="json") for m in cfg.register_map],
        "issues": [i.to_dict() for i in issues],
        "stats": stats,
        "holding_size": cfg.slave.holding_size,
        "input_size": cfg.slave.input_size,
    }


class Gateway:
    """Связывает ConfigStore, BridgeEngine и подписчиков (WebSocket)."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        *,
        data_dir: Path | str | None = None,
        cert_dir: Path | str | None = None,
        slave_factory: Callable[[AppConfig], Any] | None = None,
    ):
        self.config_path = Path(config_path) if config_path else default_config_path()
        if data_dir is not None:
            self.data_dir = Path(data_dir)
        elif config_path is not None:
            self.data_dir = self.config_path.parent
        else:
            self.data_dir = default_data_dir()
        self.log_dir = self.data_dir / "logs"
        self.cert_dir = Path(cert_dir) if cert_dir else self.data_dir / "certs"
        self.started = time.time()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue] = set()

        self.store = ConfigStore(self.config_path)
        # Первый запуск: сразу создаём config.json со значениями по умолчанию,
        # чтобы администратору было что редактировать.
        if not self.config_path.exists():
            with suppress(Exception):
                self.store.save(self.store.config)

        self.engine = BridgeEngine(
            self.store.config,
            cert_dir=self.cert_dir,
            slave_factory=slave_factory,
            on_event=self._on_engine_event,
        )

    # ------------------------------------------------------------ подписки (WS)

    def _on_engine_event(self, event: dict) -> None:
        loop = self.loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._fanout, event)
        except RuntimeError:
            pass

    def _fanout(self, event: dict) -> None:
        for q in list(self._subscribers):
            try:
                if q.full():
                    with suppress(asyncio.QueueEmpty):
                        q.get_nowait()
                q.put_nowait(event)
            except Exception:
                pass

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    # ------------------------------------------------------------- снимки/статус

    def status_payload(self) -> dict:
        return {
            "engine": self.engine.status(),
            "config": self.store.public_config(),
            "values": self.engine.values_snapshot(),
            "map": map_payload(self.store.config),
            "version": __version__,
            "paths": {
                "config": str(self.config_path),
                "data": str(self.data_dir),
                "logs": str(self.log_dir),
                "certs": str(self.cert_dir),
            },
            "time": time.time(),
        }

    # ------------------------------------------------------ сохранение конфигурации

    @staticmethod
    def _engine_changed(old: AppConfig, new: AppConfig) -> bool:
        """Затрагивают ли изменения то, что использует движок."""
        return (
            old.opc.model_dump_json() != new.opc.model_dump_json()
            or old.opc.password != new.opc.password
            or old.transport.model_dump_json() != new.transport.model_dump_json()
            or old.serial.model_dump_json() != new.serial.model_dump_json()
            or old.slave.model_dump_json() != new.slave.model_dump_json()
            or old.register_map != new.register_map
            or old.quality_mode != new.quality_mode
        )

    async def save_and_apply(self, new_cfg: AppConfig) -> None:
        """Сохранить конфигурацию на диск и применить её к движку."""
        old = self.store.config
        self.store.save(new_cfg)
        level = new_cfg.general.log_level
        logging.getLogger().setLevel(getattr(logging, level, logging.INFO))
        log.info("Конфигурация сохранена: %s", self.config_path)
        if self._engine_changed(old, new_cfg):
            await self.engine.apply_config(new_cfg)
        else:
            # Изменились только веб/общие параметры — движок не трогаем
            self.engine.config = new_cfg.model_copy(deep=True)

    async def start_engine(self) -> None:
        await self.engine.start()

    async def stop_engine(self) -> None:
        await self.engine.stop()

    async def restart_engine(self) -> None:
        await self.engine.restart()
