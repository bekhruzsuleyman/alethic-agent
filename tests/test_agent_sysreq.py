from alethic.agent import sysreq

GB = sysreq.GB
CFG = {"n_layers": 24, "d_model": 1024, "n_heads": 16, "n_kv_heads": 4, "head_dim": 64, "ffn_hidden": 2560,
       "vocab_size": 50000, "max_seq_len": 4096}


def test_needs_are_computed_from_the_model_not_a_fixed_size():
    assert sysreq.params_from_config(CFG) == 302908416                       # Alethic-300M, output tied to embedding
    assert sysreq.kv_cache_bytes(CFG) == 192 * 1024 ** 2
    small = sysreq.need_ram(CFG, 1_211_700_000)
    big = dict(CFG, n_layers=48, d_model=2048, n_heads=32, n_kv_heads=8, ffn_hidden=5632)   # a ~1B-class shape
    assert sysreq.need_ram(big, None) > 3 * small                             # bigger model -> bigger need, no constants
    assert sysreq.need_ram(CFG, None) == sysreq.need_ram(dict(CFG, expected_params=302908416), None)


def test_verdicts_ok_tight_and_no():
    need = sysreq.need_ram(CFG, None)
    assert sysreq.check("M", CFG, None, mem=lambda: (16 * GB, 8 * GB), bits=64).verdict == "ok"
    t = sysreq.check("M", CFG, None, mem=lambda: (16 * GB, need // 2), bits=64)
    assert t.verdict == "tight" and "Close other programs" in t.message
    n = sysreq.check("M", CFG, None, mem=lambda: (need - 1, need - 1), bits=64)
    assert n.verdict == "no" and "API / subscription" in n.message and "M needs about" in n.message
    assert sysreq.check("M", CFG, None, mem=lambda: (16 * GB, 8 * GB), bits=32).verdict == "no"
    assert sysreq.check("M", CFG, None, mem=lambda: (0, 0), bits=64).verdict == "ok"     # unreadable: never block


def test_disk_space_is_checked_only_for_a_download(tmp_path):
    w = 2 * GB
    assert "free disk space" in sysreq.check_disk("M", w, str(tmp_path), free_fn=lambda f: GB)
    assert sysreq.check_disk("M", w, str(tmp_path), free_fn=lambda f: 10 * GB) == ""
    assert sysreq.check_disk("M", None, str(tmp_path), free_fn=lambda f: 1) == ""


def test_preflight_uses_the_local_file_size_and_blocks_before_downloading(tmp_path):
    cfg = tmp_path / "model.yaml"
    cfg.write_text("\n".join("%s: %s" % kv for kv in CFG.items()))
    local = tmp_path / "models" / "model-x.pt"
    asked = []

    def size(repo, f):
        asked.append(f)
        return 64 * GB                                       # a huge future model on Hugging Face
    c = sysreq.preflight("Alethic X", str(cfg), str(local), "r", "x.pt", mem=lambda: (16 * GB, 12 * GB), size_fn=size,
                         free_fn=lambda f: 500 * GB)
    assert c.verdict == "no" and asked == ["x.pt"] and "API" in c.message
    local.parent.mkdir()
    local.write_bytes(b"0" * 1000)                           # already here: its own size counts, nothing is asked
    c = sysreq.preflight("Alethic X", str(cfg), str(local), "r", "x.pt", mem=lambda: (16 * GB, 12 * GB), size_fn=size)
    assert c.verdict == "ok" and asked == ["x.pt"]
    c = sysreq.preflight("Alethic X", str(cfg), str(tmp_path / "y.pt"), "r", "y.pt", mem=lambda: (16 * GB, 12 * GB),
                         size_fn=lambda r, f: GB, free_fn=lambda f: GB // 2)
    assert c.verdict == "no" and "disk" in c.message


def test_memory_probe_returns_numbers_on_this_machine():
    total, free = sysreq.memory()
    assert total >= free >= 0
