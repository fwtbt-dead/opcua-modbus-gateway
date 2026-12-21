import json

import pytest
from pydantic import ValidationError

from opcmodbus import secrets
from opcmodbus.config import (
    AppConfig,
    ConfigStore,
    OpcConfig,
    SerialConfig,
    SlaveConfig,
    TransportConfig,
    config_from_file_data,
    config_to_file_data,
)
from opcmodbus.mapping.model import Area, DataType, TagMapping


class TestModels:
    def test_defaults(self):
        cfg = AppConfig()
        assert cfg.opc.endpoint == "opc.tcp://localhost:4840"
        assert cfg.slave.unit_id == 1
        assert cfg.web.host == "127.0.0.1"
        assert cfg.general.autostart is True
        assert cfg.register_map == []
        assert cfg.transport.mode == "rtu"
        assert cfg.transport.host == "0.0.0.0"
        assert cfg.transport.port == 502
        assert cfg.transport.is_tcp is False
        assert cfg.quality_mode == "good_only"

    def test_quality_mode_validation(self):
        assert AppConfig(quality_mode="good_or_uncertain").quality_mode == "good_or_uncertain"
        with pytest.raises(ValidationError):
            AppConfig(quality_mode="uncertain_only")

    @pytest.mark.parametrize("policy,mode", [("Basic256Sha256", "None"), ("None", "Sign"), ("None", "SignAndEncrypt")])
    def test_bad_security_combos(self, policy, mode):
        with pytest.raises(ValidationError):
            OpcConfig(security_policy=policy, security_mode=mode)

    def test_good_security_combos(self):
        assert OpcConfig(security_policy="None", security_mode="None").security_policy == "None"
        c = OpcConfig(security_policy="Basic256Sha256", security_mode="SignAndEncrypt")
        assert c.security_mode == "SignAndEncrypt"

    def test_unknown_security(self):
        with pytest.raises(ValidationError):
            OpcConfig(security_policy="Unknown")

    def test_serial_validation(self):
        with pytest.raises(ValidationError):
            SerialConfig(port="  ")
        with pytest.raises(ValidationError):
            SerialConfig(stopbits=3)
        with pytest.raises(ValidationError):
            SerialConfig(parity="X")

    @pytest.mark.parametrize("unit", [0, 248])
    def test_slave_unit_range(self, unit):
        with pytest.raises(ValidationError):
            SlaveConfig(unit_id=unit)

    def test_transport_validation(self):
        t = TransportConfig(mode="rtu_tcp", host=" 127.0.0.1 ", port=5020)
        assert t.mode == "rtu_tcp" and t.host == "127.0.0.1"
        assert t.is_tcp is True and t.endpoint == "127.0.0.1:5020"
        assert TransportConfig(mode="tcp").is_tcp is True
        assert TransportConfig().is_tcp is False
        with pytest.raises(ValidationError):
            TransportConfig(mode="udp")
        with pytest.raises(ValidationError):
            TransportConfig(host="   ")
        for port in (0, 65536):
            with pytest.raises(ValidationError):
                TransportConfig(port=port)

    def test_legacy_config_without_transport(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps({"version": 1, "serial": {"port": "COM4"}}), encoding="utf-8"
        )
        store = ConfigStore(path)
        assert store.config.transport.mode == "rtu"
        assert store.config.serial.port == "COM4"
        assert store.config.quality_mode == "good_only"
        assert config_from_file_data({"serial": {"port": "COM5"}}).transport.mode == "rtu"
        assert config_from_file_data({"serial": {"port": "COM5"}}).quality_mode == "good_only"

    def test_tag_validation(self):
        with pytest.raises(ValidationError):
            TagMapping(node_id=" ")
        with pytest.raises(ValidationError):
            TagMapping(node_id="i=1", address=70000)
        with pytest.raises(ValidationError):
            TagMapping(node_id="i=1", deadband=-1)


class TestSecrets:
    def test_roundtrip(self):
        token = secrets.protect("S3cret-Пароль!")
        assert token
        assert "S3cret" not in token
        assert secrets.unprotect(token) == "S3cret-Пароль!"

    def test_empty(self):
        assert secrets.protect("") == ""
        assert secrets.unprotect("") == ""

    def test_garbage(self):
        assert secrets.unprotect("dpapi:AAAA") == ""
        assert secrets.unprotect("что-то непонятное") == ""

    def test_dpapi_used_on_windows(self):
        if secrets.dpapi_available():
            assert secrets.protect("x").startswith("dpapi:")


class TestConfigStore:
    def test_password_not_stored_in_plaintext(self, tmp_path):
        cfg = AppConfig()
        cfg.opc.username = "operator"
        cfg.opc.password = "VerySecret123"
        data = config_to_file_data(cfg)
        text = json.dumps(data, ensure_ascii=False)
        assert "VerySecret123" not in text
        assert data["opc"]["password_enc"]
        assert "password" not in data["opc"]

        restored = config_from_file_data(data)
        assert restored.opc.password == "VerySecret123"
        assert restored.opc.username == "operator"

    def test_save_load_roundtrip(self, tmp_path):
        path = tmp_path / "sub" / "config.json"
        store = ConfigStore(path)  # файла нет — значения по умолчанию
        assert store.config.slave.unit_id == 1
        cfg = store.config.model_copy(deep=True)
        cfg.slave.unit_id = 7
        cfg.serial.port = "COM5"
        cfg.opc.password = "pw"
        cfg.quality_mode = "good_or_uncertain"
        cfg.register_map.append(
            TagMapping(node_id="ns=2;s=Temp", name="Температура", datatype=DataType.float,
                       word_order="CDAB", area=Area.input, address=10, gain=0.1)
        )
        store.save(cfg)
        assert path.exists()
        assert not path.with_name("config.json.tmp").exists()

        store2 = ConfigStore(path)
        assert store2.config.slave.unit_id == 7
        assert store2.config.serial.port == "COM5"
        assert store2.config.opc.password == "pw"
        assert store2.config.quality_mode == "good_or_uncertain"
        m = store2.config.register_map[0]
        assert m.name == "Температура"
        assert m.address == 10
        assert m.area is Area.input
        assert m.gain == 0.1

    def test_public_config_hides_password(self, tmp_path):
        store = ConfigStore(tmp_path / "config.json")
        cfg = store.config.model_copy(deep=True)
        cfg.opc.password = "secret"
        store.save(cfg)
        public = store.public_config()
        assert public["opc"]["password_set"] is True
        assert "password" not in public["opc"]
        assert "password_enc" not in public["opc"]
        assert "secret" not in json.dumps(public, ensure_ascii=False)

    def test_transport_roundtrip(self, tmp_path):
        path = tmp_path / "config.json"
        store = ConfigStore(path)
        cfg = store.config.model_copy(deep=True)
        cfg.transport.mode = "tcp"
        cfg.transport.host = "127.0.0.1"
        cfg.transport.port = 1502
        store.save(cfg)
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["transport"] == {"mode": "tcp", "host": "127.0.0.1", "port": 1502}
        loaded = ConfigStore(path).config
        assert loaded.transport.mode == "tcp"
        assert loaded.transport.host == "127.0.0.1"
        assert loaded.transport.port == 1502

    def test_legacy_plaintext_password_migrated(self, tmp_path):
        raw = AppConfig().model_dump(mode="json")
        raw["opc"]["password"] = "legacy"
        cfg = config_from_file_data(raw)
        assert cfg.opc.password == "legacy"
        saved = config_to_file_data(cfg)
        assert "legacy" not in json.dumps(saved, ensure_ascii=False)
        assert config_from_file_data(saved).opc.password == "legacy"
