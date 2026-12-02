import json

import pytest

from lisp.core.collections.dotdict import DotDict, PathError
from lisp.core.configuration import (
    DummyConfiguration,
    JSONFileConfiguration,
)


class TestDotDict:
    def test_get_set_simple(self):
        cd = DotDict(root={"a": 1})
        assert cd.get("a") == 1

    def test_set_new_key(self):
        cd = DotDict()
        cd.set("x", 42)
        assert cd.get("x") == 42

    def test_nested_access(self):
        cd = DotDict(root={"a": {"b": {"c": 99}}})
        assert cd.get("a.b.c") == 99

    def test_nested_set_one_level(self):
        cd = DotDict()
        cd.set("a.b", "value")
        assert cd.get("a.b") == "value"

    def test_deep_nested_set_creates_every_missing_level(self):
        cd = DotDict()
        cd.set("a.b.c", "value")
        assert cd.get("a.b.c") == "value"
        assert cd.deep_copy() == {"a": {"b": {"c": "value"}}}

    def test_set_through_a_non_dict_raises(self):
        cd = DotDict(root={"a": 1})
        with pytest.raises(PathError):
            cd.set("a.b", "value")
        with pytest.raises(PathError):
            cd.pop("a.b")

    def test_move(self):
        cd = DotDict(root={"old": {"x": 1}})
        cd.move("old.x", "new.deep.x")
        assert cd.deep_copy() == {"old": {}, "new": {"deep": {"x": 1}}}

    def test_wraps_root_without_copying(self):
        root = {"a": 1}
        DotDict(root).set("b.c", 2)
        assert root == {"a": 1, "b": {"c": 2}}

    def test_getitem_setitem(self):
        cd = DotDict()
        cd["key"] = "val"
        assert cd["key"] == "val"

    def test_get_missing_raises(self):
        cd = DotDict()
        with pytest.raises(PathError):
            cd.get("missing")

    def test_get_missing_with_default(self):
        cd = DotDict()
        assert cd.get("missing", default="fallback") == "fallback"

    def test_pop(self):
        cd = DotDict(root={"a": 1})
        val = cd.pop("a")
        assert val == 1
        with pytest.raises(PathError):
            cd.get("a")

    def test_delitem(self):
        cd = DotDict(root={"a": 1})
        del cd["a"]
        with pytest.raises(PathError):
            cd.get("a")

    def test_contains(self):
        cd = DotDict(root={"a": {"b": 1}})
        assert "a.b" in cd
        assert "a.c" not in cd
        assert "missing" not in cd

    def test_update(self):
        cd = DotDict(root={"a": 1, "b": 2})
        cd.update({"b": 99, "c": 3})
        assert cd.get("a") == 1
        assert cd.get("b") == 99
        assert cd.get("c") == 3

    def test_deep_copy(self):
        cd = DotDict(root={"a": [1, 2]})
        copy = cd.deep_copy()
        copy["a"].append(3)
        assert cd.get("a") == [1, 2]

    def test_set_returns_true_on_change(self):
        cd = DotDict(root={"a": 1})
        assert cd.set("a", 2) is True

    def test_set_returns_false_on_no_change(self):
        cd = DotDict(root={"a": 1})
        assert cd.set("a", 1) is False

    def test_empty_separator_raises(self):
        with pytest.raises(ValueError):
            DotDict(separator="")

    def test_non_str_separator_raises(self):
        with pytest.raises(TypeError):
            DotDict(separator=123)

    def test_non_dict_root_raises(self):
        with pytest.raises(TypeError):
            DotDict(root="not_a_dict")


class TestDummyConfiguration:
    def test_changed_signal(self):
        conf = DummyConfiguration(root={"a": 1})
        changes = []

        # Must use named function, not lambda (weakref!)
        def on_changed(path, value):
            changes.append((path, value))

        conf.changed.connect(on_changed)
        conf.set("a", 2)
        assert changes == [("a", 2)]

    def test_no_signal_on_same_value(self):
        conf = DummyConfiguration(root={"a": 1})
        changes = []

        def on_changed(path, value):
            changes.append((path, value))

        conf.changed.connect(on_changed)
        conf.set("a", 1)
        assert changes == []

    def test_updated_signal(self):
        conf = DummyConfiguration(root={"a": 1, "b": 2})
        updates = []

        def on_updated(diff):
            updates.append(diff)

        conf.updated.connect(on_updated)
        conf.update({"a": 99})
        assert updates == [{"a": 99}]

    def test_update_no_signal_if_same(self):
        conf = DummyConfiguration(root={"a": 1})
        updates = []

        def on_updated(diff):
            updates.append(diff)

        conf.updated.connect(on_updated)
        conf.update({"a": 1})
        assert updates == []

    def test_read_write_noop(self):
        conf = DummyConfiguration()
        conf.read()
        conf.write()


class TestJSONFileConfiguration:
    def test_read_write_roundtrip(self, tmp_path):
        default_path = tmp_path / "default.json"
        user_path = tmp_path / "user.json"

        default_data = {"_version_": "1", "setting": "value"}
        default_path.write_text(json.dumps(default_data))

        conf = JSONFileConfiguration(str(user_path), str(default_path))
        assert conf.get("setting") == "value"

        conf.set("setting", "new_value")
        conf.write()

        conf2 = JSONFileConfiguration(
            str(user_path), str(default_path)
        )
        assert conf2.get("setting") == "new_value"

    def test_version_mismatch_resets(self, tmp_path):
        default_path = tmp_path / "default.json"
        user_path = tmp_path / "user.json"

        default_path.write_text(
            json.dumps({"_version_": "2", "x": "new"})
        )
        user_path.write_text(
            json.dumps({"_version_": "1", "x": "old"})
        )

        conf = JSONFileConfiguration(str(user_path), str(default_path))
        assert conf.get("x") == "new"

    def test_missing_user_file_copies_default(self, tmp_path):
        default_path = tmp_path / "default.json"
        user_path = tmp_path / "user.json"

        default_path.write_text(json.dumps({"_version_": "1", "a": 1}))

        conf = JSONFileConfiguration(str(user_path), str(default_path))
        assert conf.get("a") == 1
