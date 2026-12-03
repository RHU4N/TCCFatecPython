import json
import os
import time
from pathlib import Path

import pytest

from src.storage import shared_file
from src.storage.shared_file import _remove_owned_lock, shared_file_lock


def test_active_lock_is_not_recovered_after_stale_threshold(tmp_path):
    target = tmp_path / "active.json"
    with shared_file_lock(target, stale_after=.03):
        time.sleep(.10)
        with pytest.raises(TimeoutError):
            with shared_file_lock(target, retries=1, retry_delay=0, stale_after=.03):
                pass


def test_abandoned_stale_lock_is_recovered(tmp_path):
    target = tmp_path / "abandoned.json"
    lock = tmp_path / "abandoned.json.lock"
    lock.write_text("abandoned", encoding="utf-8")
    old = time.time() - 60
    os.utime(lock, (old, old))
    with shared_file_lock(target, retries=1, retry_delay=0, stale_after=.01):
        assert lock.exists()
    assert not lock.exists()


def test_only_matching_owner_token_removes_lock(tmp_path):
    lock = tmp_path / "owned.lock"
    lock.write_text(json.dumps({"token": "new-owner"}), encoding="utf-8")
    _remove_owned_lock(lock, "old-owner")
    assert lock.exists()
    _remove_owned_lock(lock, "new-owner")
    assert not lock.exists()


def test_file_lock_retries_transient_windows_permission_error(tmp_path, monkeypatch):
    target = tmp_path / "transient.json"
    real_open = shared_file.os.open
    calls = {"n": 0}

    def flaky_open(path, flags, *args, **kwargs):
        if Path(path).name == "transient.json.lock" and calls["n"] < 2:
            calls["n"] += 1
            raise PermissionError("WinError 5 transient delete-pending")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(shared_file.os, "name", "nt")
    monkeypatch.setattr(shared_file.os, "open", flaky_open)
    with shared_file_lock(target, retries=10, retry_delay=.01):
        assert (tmp_path / "transient.json.lock").exists()
    assert calls["n"] == 2
    assert not (tmp_path / "transient.json.lock").exists()


def test_file_lock_reraises_persistent_acl_permission_error(tmp_path, monkeypatch):
    target = tmp_path / "denied.json"

    def always_denied(_path, _flags, *args, **kwargs):
        raise PermissionError("ACL denies creation")

    monkeypatch.setattr(shared_file.os, "name", "nt")
    monkeypatch.setattr(shared_file.os, "open", always_denied)
    started = time.monotonic()
    with pytest.raises(PermissionError):
        with shared_file_lock(target, retries=300, retry_delay=.1):
            pass
    assert time.monotonic() - started < 2.0
