import io
import json

from alethic.agent import updater


def rel(tag="v0.2.0", digest="sha256:" + "a" * 64, name=updater.ASSET, **kw):
    r = {"tag_name": tag, "body": "faster startup\nsha256: " + "b" * 64, "draft": False, "prerelease": False,
         "assets": [{"name": name, "browser_download_url": "https://x/setup.exe", "size": 5, "digest": digest}]}
    r.update(kw)
    return r


def test_versions_compare_as_numbers_not_text():
    assert updater.parse_version("v0.10.2-beta") == (0, 10, 2)
    assert updater.is_newer("v0.10.0", "0.9.9") and updater.is_newer("0.2", "0.1.9")
    assert not updater.is_newer("0.1.0", "0.1.0") and not updater.is_newer("0.1", "0.1.0")
    assert not updater.is_newer("nightly", "0.1.0")


def test_release_info_needs_the_setup_exe_and_prefers_githubs_digest():
    info = updater.release_info(rel())
    assert info["version"] == "0.2.0" and info["sha256"] == "a" * 64 and info["size"] == 5
    assert "faster startup" in info["notes"] and "sha256" not in info["notes"]
    assert updater.release_info(rel(digest=None))["sha256"] == "b" * 64          # falls back to the release text
    assert updater.release_info(rel(name="other.zip")) is None
    assert updater.release_info(rel(draft=True)) is None and updater.release_info(rel(prerelease=True)) is None


def test_check_asks_github_once_a_day_and_survives_being_offline(tmp_path):
    path, calls, t = str(tmp_path / "update.json"), [], [1000.0]

    def fetch(url):
        calls.append(url)
        return rel()
    assert updater.check(fetch=fetch, now=lambda: t[0], path=path, local="0.1.0")["version"] == "0.2.0"
    t[0] += 3600
    assert updater.check(fetch=fetch, now=lambda: t[0], path=path, local="0.1.0") and len(calls) == 1   # cached
    assert updater.check(fetch=fetch, now=lambda: t[0], path=path, local="0.2.0") is None             # up to date
    t[0] += updater.CHECK_EVERY

    def offline(url):
        raise OSError("no network")
    assert updater.check(fetch=offline, now=lambda: t[0], path=path, local="0.1.0")["version"] == "0.2.0"
    (tmp_path / "update.json").write_text("{broken")
    assert updater.check(fetch=offline, now=lambda: t[0], path=path, local="0.1.0") is None


def test_checker_shows_the_notice_once_and_only_when_newer():
    c = updater.Checker(lambda: {"version": "0.2.0"}).start()
    c.done.wait(2)
    assert "0.2.0" in c.notice() and c.notice() is None
    c = updater.Checker(lambda: None).start()
    c.done.wait(2)
    assert c.notice() is None


class Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def test_download_checks_size_and_sha256_and_leaves_no_half_file(tmp_path):
    import hashlib
    import pytest
    data = b"hello"
    ok = {"version": "0.2.0", "url": "u", "size": 5, "sha256": hashlib.sha256(data).hexdigest()}
    path = updater.download(ok, str(tmp_path), open_url=lambda u: Body(data))
    assert open(path, "rb").read() == data
    with pytest.raises(ValueError):
        updater.download(dict(ok, sha256="0" * 64), str(tmp_path / "b"), open_url=lambda u: Body(data))
    with pytest.raises(ValueError):
        updater.download(ok, str(tmp_path / "c"), open_url=lambda u: Body(b"hel"))
    assert not list((tmp_path / "b").iterdir()) and not list((tmp_path / "c").iterdir())


def test_update_command_installs_only_from_the_exe_and_never_touches_models():
    started = []
    msg, quit_now = updater.run_update(check_fn=lambda force: None, frozen=True)
    assert "newest" in msg and not quit_now
    info = {"version": "0.2.0", "size": 10}
    msg, quit_now = updater.run_update(check_fn=lambda force: info, frozen=False)
    assert "git pull" in msg and not quit_now
    msg, quit_now = updater.run_update(say=lambda m: None, check_fn=lambda force: info, frozen=True,
                                       download_fn=lambda i, f, progress: "C:/t/setup.exe",
                                       start_fn=lambda *a: started.append(a))
    assert quit_now and started and started[0][2] == "0.2.0"

    def broken(i, f, progress):
        raise ValueError("sha256 does not match")
    msg, quit_now = updater.run_update(say=lambda m: None, check_fn=lambda force: info, frozen=True, download_fn=broken)
    assert "nothing was changed" in msg and not quit_now


def test_install_script_runs_quietly_without_weights_and_reopens_alethic():
    s = updater.installer_script(r"C:\T\setup.exe", r"C:\Users\b\AppData\Local\Programs\Alethic", "0.2.0")
    assert '/quiet /no-weights "/dir=C:\\Users\\b\\AppData\\Local\\Programs\\Alethic"' in s
    assert "alethic.exe" in s and s.count("del ") == 1 and 'del "C:\\T\\setup.exe"' in s and "rmdir" not in s
