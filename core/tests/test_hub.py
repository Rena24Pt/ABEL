"""The model hub: names, hosts, the fit estimate, the site's answers, and the download with its checks."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from abel_core import hub
from abel_core.hub import Hub, HubError, Machine, Pack, Repo

BODY = bytes(range(256)) * 4000  # about 1 MB
SHA = hashlib.sha256(BODY).hexdigest()
THIS = Machine(vram_mb=16303, ram_mb=31956)


class Site(BaseHTTPRequestHandler):
    """A stand-in for the site: a search, a file list and one file, with switches for bad behaviour."""

    mode = "ok"
    asked: list[tuple[str, str | None]] = []

    def log_message(self, *args):  # noqa: ANN002
        pass

    def _json(self, data, link=None):
        raw = json.dumps(data).encode()
        self.send_response(200)
        if link:
            self.send_header("Link", link)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        Site.asked.append((self.path, self.headers.get("Range")))
        if self.path.startswith("/api/models?") and "cursor=" in self.path:
            last = "cursor=TWO" not in self.path
            self._json([{"id": "third/Last-Basalt" if last else "second/More-Basalt", "downloads": 2, "likes": 0}],
                       None if last else '<https://example.org/api/models?cursor=THREE>; rel="next"')  # fmt: skip
        elif self.path.startswith("/api/models?"):
            self._json([{"id": "maker/Tiny-Basalt", "downloads": 12, "likes": 3, "tags": ["basalt"]},
                        {"id": "other/Tiny-uncensored-Basalt", "downloads": 5, "likes": 1, "tags": ["basalt", "uncensored"]},
                        {"id": "../evil", "downloads": 1}, {"id": "hidden/One", "private": True}, "junk"],
                       '<https://huggingface.co/api/models?filter=basalt&cursor=TWO>; rel="next", <https://x/y>; rel="prev"')  # fmt: skip
        elif "/paged/" in self.path and "/tree/main" in self.path:
            more = "cursor=PAGE2" not in self.path
            if not more and Site.mode == "page2fails":
                self.send_error(500)
                return
            name, size = ("first-NVFP4.basalt", len(BODY)) if more else ("second-NVFP4.basalt", 3)
            self._json([{"type": "file", "path": name, "size": size, "lfs": {"oid": SHA, "size": size}}],
                       '<https://huggingface.co/api/models/maker/paged/tree/main?cursor=PAGE2>; rel="next"' if more else None)  # fmt: skip
        elif self.path.endswith("/tree/main"):
            if "nothing" in self.path:
                self.send_error(404)
                return
            self._json([{"type": "file", "path": "README.md", "size": 10},
                        {"type": "file", "path": "tiny-NVFP4.basalt", "size": 15, "lfs": {"oid": SHA, "size": len(BODY)}},
                        {"type": "file", "path": "no-hash.basalt", "size": 99},
                        {"type": "file", "path": "sub/inner.basalt", "size": 9, "lfs": {"oid": SHA, "size": 9}},
                        {"type": "file", "path": "tiny-MXFP8.basalt", "size": 15, "lfs": {"oid": "0" * 64, "size": len(BODY)}}])  # fmt: skip
        elif "/resolve/main/" in self.path:
            if Site.mode == "elsewhere":
                self.send_response(302)
                self.send_header("Location", "https://example.org/file")
                self.end_headers()
                return
            if Site.mode == "plain":
                self.send_response(302)
                self.send_header("Location", "http://huggingface.co/file")
                self.end_headers()
                return
            body = BODY + b"more" if Site.mode == "longer" else BODY
            start = 0
            rng = self.headers.get("Range")
            if rng and Site.mode != "whole":
                start = int(rng.split("=")[1].rstrip("-"))
                self.send_response(206)
            else:
                self.send_response(200)
            cut = len(body) // 2 if Site.mode in ("breaks", "trickle") else len(body)
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            try:
                self.wfile.write(body[start:cut])
                if Site.mode == "trickle":  # the rest comes slowly, under any timeout
                    self.wfile.flush()
                    time.sleep(4)
                    self.wfile.write(body[cut:])
            except OSError:
                pass
        else:
            self.send_error(404)


@pytest.fixture
def site():
    Site.mode, Site.asked = "ok", []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def models(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(hub, "KEEP_FREE_BYTES", 0)
    folder = tmp_path / "models"
    folder.mkdir()
    return folder


def run(the: Hub, name: str = "tiny-NVFP4.basalt") -> hub.Progress:
    repo, pack, _ = the.check("maker/Tiny-Basalt", name)
    the.start(repo, pack)
    the.wait()
    assert the.progress is not None
    return the.progress


# --- names and hosts


@pytest.mark.parametrize("bad", ["", "one", "a/b/c", "../x/y", "a/..", "a/b c", "a/.hidden", "-a/b", "a/" + "b" * 97, "https://x/y"])
def test_a_repository_is_owner_slash_name(bad: str) -> None:
    with pytest.raises(HubError):
        hub.repo_name(bad)
    assert hub.repo_name(" jesdga/Qwen4-35B-A3B-Basalt ") == "jesdga/Qwen4-35B-A3B-Basalt"


@pytest.mark.parametrize("bad", ["", "model.gguf", "x.basalt.sh", "../x.basalt", "sub/x.basalt", ".x.basalt", "x y.basalt", "/etc/x.basalt", "x..basalt", "a" * 160 + ".basalt"])
def test_only_a_plain_pack_name_is_a_file(bad: str) -> None:
    with pytest.raises(HubError):
        hub.file_name(bad)
    assert hub.file_name("Qwen4-35B-A3B-NVFP4.basalt") == "Qwen4-35B-A3B-NVFP4.basalt"


def test_requests_go_to_the_site_and_its_file_hosts_only() -> None:
    for good in ("https://huggingface.co/api/models", "https://us.aws.cdn.hf.co/x", "https://cdn-lfs.huggingface.co/x", "https://huggingface.co:443/x"):
        assert hub.allowed(good), good
    for bad in ("http://huggingface.co/x", "https://example.org/x", "https://huggingface.co.evil.org/x", "https://evilhf.co/x", "https://hf.co.evil/x",
                "https://" + "someone" + ":" + "word" + "@" + "huggingface.co/x", "https://huggingface.co:8443/x", "https://.hf.co/x", "ftp://huggingface.co/x", "https:///x", "file:///etc/passwd"):  # fmt: skip
        assert not hub.allowed(bad), bad


# --- the fit estimate


def test_the_fit_is_worked_out_from_sizes() -> None:
    assert hub.fit(8 * 1024**3, THIS).verdict == "fits"  # all of it on the card
    known = hub.fit(34_384_266_513, THIS)  # the pack that was measured on this machine: it runs, with little memory left
    assert known.verdict == "tight" and "on the card" in known.line and "of this machine's memory" in known.line
    assert hub.fit(61_871_688_510, THIS).verdict == "too_large"
    assert hub.fit(34_384_266_513, Machine(24000, 64000)).verdict == "fits"
    assert hub.fit(1, Machine(None, 31956)).verdict == "unknown" and hub.fit(0, THIS).verdict == "unknown"


def test_a_repository_says_which_of_its_packs_run_here() -> None:
    repo = Repo("a/b", packs=(Pack("m-NVFP4.basalt", 34_384_266_513, SHA), Pack("m-MXFP8.basalt", 61_871_688_510, SHA)))
    assert hub.best(repo, THIS) == "NVFP4 34 GB: tight, MXFP8 62 GB: too large"
    odd = Repo("a/b", packs=(Pack("Model-UD-IQ1_S.basalt", 8 * 1024**3, SHA), Pack("Model-UD-IQ2_XS.basalt", 9 * 1024**3, SHA)))
    assert hub.best(odd, THIS) == "IQ1_S 9 GB: fits, IQ2_XS 10 GB: fits" and hub.best(Repo("a/b", packs=(Pack("one.basalt", 8 * 1024**3, SHA),)), THIS) == "one 9 GB: fits"
    assert hub.best(Repo("a/b"), THIS) == "files not listed" and hub.best(Repo("a/b", packs=()), THIS) == "no model pack in it"
    assert Repo("x/Model-abliterated-Basalt").freer and Repo("x/M", tags=("uncensored",)).freer and not Repo("x/M").freer
    assert Repo("jesdga/M").official and not Repo("jesdga2/M").official


# --- what the site says


def test_a_search_lists_repositories_with_their_packs(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    found = the.search("  tiny   model ")
    assert [repo.id for repo in found] == ["maker/Tiny-Basalt", "other/Tiny-uncensored-Basalt"]  # the odd ones are left out
    assert [pack.name for pack in found[0].packs] == ["tiny-NVFP4.basalt", "tiny-MXFP8.basalt"]  # no README, no file without a hash, none in a folder
    assert found[0].packs[0].sha256 == SHA and found[0].packs[0].size == len(BODY)
    assert the.shown == ("search", "tiny model") and "search=tiny+model" in Site.asked[0][0] and "filter=basalt" in Site.asked[0][0]
    the.search("")
    assert "search=" not in Site.asked[-3][0] and "author=" not in Site.asked[-3][0]  # no text: every pack, most downloaded first


def test_a_search_text_that_looks_like_a_key_is_not_sent(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    with pytest.raises(HubError, match="not sent"):
        the.search("sk-ant-api03-" + "A" * 40)
    assert Site.asked == []


def test_a_repository_whose_files_come_in_pages_lists_them_all(site: str, models: Path) -> None:
    names = [pack.name for pack in Hub(models, site=site).packs("maker/paged")]
    assert sorted(names) == ["first-NVFP4.basalt", "second-NVFP4.basalt"]
    assert names == [pack.name for pack in hub.read_packs([{"type": "file", "path": n, "size": s, "lfs": {"oid": SHA, "size": s}} for n, s in (("first-NVFP4.basalt", len(BODY)), ("second-NVFP4.basalt", 3))])], "in one order over all pages"
    Site.mode = "page2fails"
    assert [pack.name for pack in Hub(models, site=site).packs("maker/paged")] == ["first-NVFP4.basalt"], "a later page failing keeps the first"


def test_an_unknown_repository_is_said_plainly(site: str, models: Path) -> None:
    with pytest.raises(HubError, match="no such repository"):
        Hub(models, site=site).open("maker/nothing")
    with pytest.raises(HubError, match="did not answer"):
        Hub(models, site="http://127.0.0.1:9").open("maker/Tiny-Basalt")


# --- the download


def test_a_download_lands_in_the_models_folder_when_its_hash_is_right(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    told = []
    the.tell = lambda: told.append(the.progress.state)
    done = run(the)
    assert done.state == "done" and (models / "tiny-NVFP4.basalt").read_bytes() == BODY
    assert not (models / ".partial" / "tiny-NVFP4.basalt.part").exists() and told[-1] == "done"
    assert the.installed() == [("tiny-NVFP4.basalt", len(BODY))]
    with pytest.raises(HubError, match="already in the models folder"):
        the.check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")


def test_a_wrong_hash_keeps_nothing(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    done = run(the, "tiny-MXFP8.basalt")
    assert done.state == "failed" and "SHA-256" in done.problem
    assert the.installed() == [] and the.leftovers() == []


def test_a_file_larger_than_listed_keeps_nothing(site: str, models: Path) -> None:
    Site.mode = "longer"
    the = Hub(models, site=site)
    done = run(the)
    assert done.state == "failed" and "larger than the site said" in done.problem and the.installed() == [] and the.leftovers() == []


def test_a_broken_download_goes_on_from_where_it_stopped(site: str, models: Path) -> None:
    Site.mode = "breaks"
    the = Hub(models, site=site)
    first = run(the)
    assert first.state == "failed" and the.installed() == []
    assert the.leftovers() == [("tiny-NVFP4.basalt", len(BODY) // 2)]
    Site.mode = "ok"
    second = run(the)
    assert second.state == "done" and (models / "tiny-NVFP4.basalt").read_bytes() == BODY
    assert Site.asked[-1][1] == f"bytes={len(BODY) // 2}-"


def test_a_site_that_sends_the_whole_file_again_starts_over(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    (models / ".partial").mkdir()
    (models / ".partial" / "tiny-NVFP4.basalt.part").write_bytes(b"not the beginning of it")
    Site.mode = "whole"
    assert run(the).state == "done" and (models / "tiny-NVFP4.basalt").read_bytes() == BODY


def test_leftovers_that_are_not_the_file_fail_the_hash(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    (models / ".partial").mkdir()
    (models / ".partial" / "tiny-NVFP4.basalt.part").write_bytes(b"x" * 1000)
    done = run(the)
    assert done.state == "failed" and "SHA-256" in done.problem and the.leftovers() == []


@pytest.mark.parametrize("mode", ["elsewhere", "plain"])
def test_a_redirect_away_from_the_site_ends_the_download(site: str, models: Path, mode: str) -> None:
    Site.mode = mode
    the = Hub(models, site=site)
    done = run(the)
    assert done.state == "failed" and "somewhere else" in done.problem and the.installed() == []


def test_what_is_refused_before_the_owner_is_asked(site: str, models: Path, tmp_path: Path, monkeypatch) -> None:
    the = Hub(models, site=site)
    with pytest.raises(HubError, match="no such model pack"):
        the.check("maker/Tiny-Basalt", "other.basalt")
    with pytest.raises(HubError, match="plain file name"):
        the.check("maker/Tiny-Basalt", "../../x.basalt")
    with pytest.raises(HubError, match="No models folder"):
        Hub(None, site=site).check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")
    with pytest.raises(HubError, match="does not exist"):
        Hub(tmp_path / "gone", site=site).check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")
    monkeypatch.setattr(hub, "MAX_FILE_BYTES", 1000)
    with pytest.raises(HubError, match="more than"):
        the.check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")
    monkeypatch.setattr(hub, "MAX_FILE_BYTES", 80 * 1000**3)
    monkeypatch.setattr(hub, "KEEP_FREE_BYTES", 10**15)
    with pytest.raises(HubError, match="Not enough room"):
        the.check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")


def test_one_download_at_a_time_and_a_cancel_keeps_what_arrived(site: str, models: Path, monkeypatch) -> None:
    the = Hub(models, site=site)
    gate = threading.Event()
    real = the._open

    def slow(url, headers=None):
        gate.wait(5)
        return real(url, headers)

    monkeypatch.setattr(the, "_open", slow)
    repo, pack, _ = Hub(models, site=site).check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")
    the.start(repo, pack)
    with pytest.raises(HubError, match="One download at a time"):
        the.start(repo, pack)
    assert not the.discard("tiny-NVFP4.basalt")  # never while one runs
    assert the.cancel()
    gate.set()
    the.wait()
    assert the.progress.state == "cancelled" and the.installed() == [] and not the.cancel()


def test_a_cancel_does_not_wait_for_a_slow_site(site: str, models: Path) -> None:
    Site.mode = "trickle"
    the = Hub(models, site=site)
    repo, pack, _ = the.check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")
    the.start(repo, pack)
    deadline = time.monotonic() + 5
    while the.progress.done == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)  # now it waits for the rest
    began = time.monotonic()
    assert the.cancel()
    the.wait(5)
    assert time.monotonic() - began < 1.0 and the.progress.state == "cancelled"


# --- the command and the page


class _Yes:
    def __init__(self, answer: bool) -> None:
        self.answer, self.requests = answer, []

    def confirm(self, request):
        self.requests.append(request)
        return self.answer


class _Log:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def log(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class _Agent:
    def __init__(self, the: Hub, answer: bool = True) -> None:
        self._hub, self.confirmer, self.audit, self.policy = the, _Yes(answer), _Log(), None


def _hub_for(agent, monkeypatch):
    monkeypatch.setattr(hub, "for_agent", lambda _agent: agent._hub)


def test_the_command_searches_lists_and_downloads_after_a_yes(site: str, models: Path, monkeypatch) -> None:
    from abel_core import commands

    agent = _Agent(Hub(models, machine=lambda: THIS, site=site))
    _hub_for(agent, monkeypatch)
    said = commands.run_text_command(agent, "/hub search tiny")
    assert "maker/Tiny-Basalt" in said and "NVFP4 0 GB: fits" in said
    assert agent.audit.events[-1] == ("hub_search", {"chars": 4, "results": 2, "page": 1})  # how much was asked, not what
    said = commands.run_text_command(agent, "/hub files maker/Tiny-Basalt")
    assert "tiny-NVFP4.basalt" in said and "fits" in said
    said = commands.run_text_command(agent, "/hub get maker/Tiny-Basalt tiny-NVFP4.basalt")
    agent._hub.wait()
    request = agent.confirmer.requests[-1]
    shown = dict(request.details)
    assert request.action == "hub_download" and shown["SHA-256"] == SHA and shown["By"] == "maker (a third party)" and shown["Into"] == str(models)
    assert "Downloading" in said and (models / "tiny-NVFP4.basalt").read_bytes() == BODY
    assert agent.audit.events[-1][1]["outcome"] == "started"


def test_a_no_downloads_nothing_and_a_refusal_never_asks(site: str, models: Path, monkeypatch) -> None:
    from abel_core import commands

    agent = _Agent(Hub(models, machine=lambda: THIS, site=site), answer=False)
    _hub_for(agent, monkeypatch)
    assert commands.run_text_command(agent, "/hub get maker/Tiny-Basalt tiny-NVFP4.basalt") == "Nothing was downloaded."
    assert agent._hub.installed() == [] and agent._hub.progress is None and agent.audit.events[-1][1]["outcome"] == "declined"
    asked = len(agent.confirmer.requests)
    for line in ("/hub get maker/Tiny-Basalt ../x.basalt", "/hub get ../../etc x.basalt", "/hub get maker/Tiny-Basalt other.basalt", "/hub get maker/nothing a.basalt"):
        commands.run_text_command(agent, line)
    assert len(agent.confirmer.requests) == asked  # refused before anybody is asked
    assert commands.run_text_command(agent, "/hub nonsense").startswith("Usage: /hub")


def test_the_page_shows_results_files_progress_and_the_folder(site: str, models: Path, monkeypatch) -> None:
    from abel_core import commands, pages

    agent = _Agent(Hub(models, machine=lambda: THIS, site=site))
    _hub_for(agent, monkeypatch)
    asked = len(Site.asked)
    first = pages.build(agent, None, models, "hub")
    assert len(Site.asked) == asked  # drawing the page asks the site nothing
    assert first[0].entry.run == "/hub search " and first[-1].text == "No model pack yet."
    commands.run_text_command(agent, "/hub search tiny")
    found = next(block for block in pages.build(agent, None, models, "hub") if block.title.startswith("Found for"))
    assert [(row.text, row.mark, row.result) for row in found.rows] == [("maker/Tiny-Basalt", "green", ""), ("other/Tiny-uncensored-Basalt", "green", "uncensored")]
    assert found.rows[0].actions[0].run == "/hub files maker/Tiny-Basalt"
    commands.run_text_command(agent, "/hub files maker/Tiny-Basalt")
    opened = next(block for block in pages.build(agent, None, models, "hub") if block.title == "maker/Tiny-Basalt")
    assert opened.rows[0].actions[0].run == "/hub get maker/Tiny-Basalt tiny-NVFP4.basalt" and "third party" in opened.help
    agent._hub.progress = hub.Progress("maker/Tiny-Basalt", "tiny-NVFP4.basalt", 1000, done=250)
    going = pages.build(agent, None, models, "hub")[0]
    assert going.cards[0].stat == ("", 25) and going.cards[0].actions[0].run == "/hub cancel"
    agent._hub.folder = None
    assert "No models folder is set" in pages.build(agent, None, models, "hub")[-1].text
    commands.run_text_command(agent, "/hub search " + "sk-ant-api03-" + "A" * 40)
    assert "not sent" in pages.build(agent, None, models, "hub")[0].text


def test_no_brain_is_offered_anything_of_the_hub() -> None:
    import importlib
    import pkgutil

    import abel_core.tools as tools
    from abel_core.tools.base import Tool

    found = []
    for info in pkgutil.iter_modules(tools.__path__):
        module = importlib.import_module(f"abel_core.tools.{info.name}")
        assert "hub" not in vars(module) and "hub_config" not in vars(module), info.name  # no tool module even imports it
        found += [value for value in vars(module).values() if isinstance(value, type) and issubclass(value, Tool) and value is not Tool]
    assert len(found) >= 25  # the real tools were looked at
    assert not any("hub" in str(getattr(tool, "name", "")).lower() or "hugging" in (tool.__doc__ or "").lower() for tool in found)


def test_a_repository_s_page_opens_in_the_browser_and_the_list_shows_downloads_and_likes(site: str, models: Path, monkeypatch) -> None:
    from abel_core import commands, pages
    from abel_core.tools import opening

    opened = []
    monkeypatch.setattr(opening.Opener, "open", lambda self, target: opened.append(target))
    agent = _Agent(Hub(models, machine=lambda: THIS, site=site))
    _hub_for(agent, monkeypatch)
    assert "https://huggingface.co/maker/Tiny-Basalt" in commands.run_text_command(agent, "/hub web maker/Tiny-Basalt")
    assert opened == ["https://huggingface.co/maker/Tiny-Basalt"] and agent.audit.events[-1] == ("hub_web", {"repo": "maker/Tiny-Basalt"})
    for bad in ("/hub web https://example.org/x", "/hub web ../x", "/hub web maker/Tiny-Basalt?x=1", "/hub web -a/b"):
        commands.run_text_command(agent, bad)
    assert len(opened) == 1  # only a checked name ever becomes an address
    assert "12 downloads, 3 likes" in commands.run_text_command(agent, "/hub search tiny")
    found = next(block for block in pages.build(agent, None, models, "hub") if block.title.startswith("Found for"))
    assert found.rows[0].note.startswith("12 downloads, 3 likes") and found.rows[0].actions[1].run == "/hub web maker/Tiny-Basalt"
    assert hub.counts(Repo("a/b", downloads=1, likes=1)) == "1 download, 1 like"


def test_the_list_goes_on_page_by_page_and_back_without_asking_again(site: str, models: Path) -> None:
    the = Hub(models, site=site)
    the.search("")
    assert the.has_more and the.at == 0
    with pytest.raises(HubError, match="first page"):
        the.less()
    assert [repo.id for repo in the.more()] == ["second/More-Basalt"] and "cursor=TWO" in Site.asked[-2][0]
    # The mark is taken from the site's header, the address is ours: it goes to our site, wherever the header pointed.
    assert [repo.id for repo in the.more()] == ["third/Last-Basalt"] and "cursor=THREE" in Site.asked[-2][0] and not the.has_more
    with pytest.raises(HubError, match="end of the list"):
        the.more()
    asked = len(Site.asked)
    assert [repo.id for repo in the.less()] == ["second/More-Basalt"] and the.less()[0].id == "maker/Tiny-Basalt" and the.more() and len(Site.asked) == asked
    the.search("tiny")
    assert the.at == 0 and len(the.lists) == 1  # a new search starts its own list


def test_only_a_plain_mark_is_taken_from_the_link_header() -> None:
    assert hub.next_cursor('<https://huggingface.co/api/models?limit=8&cursor=abc%3D%3D>; rel="next"') == "abc=="
    for bad in (None, "", '<https://huggingface.co/api/models?cursor=abc>; rel="prev"', '<https://x/?cursor=a&cursor=b>; rel="next"',
                '<https://x/?cursor=a b>; rel="next"', '<https://x/?cursor=' + "a" * 2001 + '>; rel="next"', '<https://x/?other=1>; rel="next"', "garbage"):  # fmt: skip
        assert hub.next_cursor(bad) == "", bad


def test_the_page_offers_browsing_and_turning_pages(site: str, models: Path, monkeypatch) -> None:
    from abel_core import commands, pages

    agent = _Agent(Hub(models, machine=lambda: THIS, site=site))
    _hub_for(agent, monkeypatch)
    start = pages.build(agent, None, models, "hub")
    assert any(row.actions and row.actions[0].run == "/hub search" for block in start for row in block.rows)
    assert "Page 1. /hub next shows more." in commands.run_text_command(agent, "/hub")
    turns = lambda: [action.run for block in pages.build(agent, None, models, "hub") for row in block.rows if row.text.startswith("Page ") for action in row.actions]  # noqa: E731
    assert turns() == ["/hub next"]
    commands.run_text_command(agent, "/hub next")
    assert turns() == ["/hub previous", "/hub next"] and agent.audit.events[-1][1]["page"] == 2
    commands.run_text_command(agent, "/hub next")
    assert turns() == ["/hub previous"]
    assert commands.run_text_command(agent, "/hub next") == "That is the end of the list."


# --- part 2: the server's config file, the restart, removing a pack


CONFIG = """{
  // the model server
  "models": [
    {
      "model": "models/old-NVFP4.basalt",
      "alias": "old",
      "kv": "int8",
      "max-context": 4096
    }
  ]
}
"""


class _Answers:
    """Says yes to the named actions only, and remembers what was asked."""

    def __init__(self, *yes: str) -> None:
        self.yes, self.requests = yes, []

    def confirm(self, request):
        self.requests.append(request)
        return request.action in self.yes


@pytest.fixture
def server(tmp_path: Path, monkeypatch):
    """A models folder with two packs, a config file that names one, and an agent whose settings point at them."""
    from types import SimpleNamespace

    monkeypatch.setattr(hub, "KEEP_FREE_BYTES", 0)
    folder = tmp_path / "models"
    folder.mkdir()
    (folder / "old-NVFP4.basalt").write_bytes(b"old")
    (folder / "New-NVFP4.basalt").write_bytes(b"new")
    config = tmp_path / "server.json"
    config.write_text(CONFIG)
    ran = []

    def run(argv, **kwargs):
        ran.append(argv)
        return SimpleNamespace(returncode=0)

    agent = _Agent(Hub(folder, machine=lambda: THIS, run=run))
    agent.policy = SimpleNamespace(model_config=config, model_unit="models.service")
    _hub_for(agent, monkeypatch)
    return agent, config, folder, ran


def test_install_asks_writes_the_entry_and_then_asks_for_the_restart(server) -> None:
    from abel_core import commands, hub_config

    agent, config, folder, ran = server
    agent.confirmer = _Answers("hub_install", "hub_restart")
    said = commands.run_text_command(agent, "/hub install New-NVFP4.basalt")
    assert said == "new-nvfp4 is in the model server's config file. The model server was restarted."
    assert [r.action for r in agent.confirmer.requests] == ["hub_install", "hub_restart"]
    shown = dict(agent.confirmer.requests[0].details)
    assert shown["Config file"] == str(config) and '"max-context": 4096' in shown["Entry"] and shown["Name on the server"] == "new-nvfp4"
    listed = hub_config.models(config.read_text())
    assert listed[1] == {"model": "models/New-NVFP4.basalt", "alias": "new-nvfp4", "kv": "int8", "max-context": 4096} and "// the model server" in config.read_text()
    assert ran == [["systemctl", "--user", "restart", "models.service"]] and not agent._hub.restart_due
    assert [p.read_text() for p in config.parent.glob("server.json.bak-*")] == [CONFIG]
    assert [e for e, _ in agent.audit.events] == ["hub_install", "hub_restart"]
    assert "already lists that file" in commands.run_text_command(agent, "/hub install New-NVFP4.basalt other")


def test_a_no_changes_nothing_and_a_declined_restart_is_remembered(server) -> None:
    from abel_core import commands, pages

    agent, config, folder, ran = server
    agent.confirmer = _Answers()
    assert commands.run_text_command(agent, "/hub install New-NVFP4.basalt mine") == "Nothing was changed."
    assert config.read_text() == CONFIG and ran == [] and not list(config.parent.glob("*.bak-*"))
    agent.confirmer = _Answers("hub_install")
    said = commands.run_text_command(agent, "/hub install New-NVFP4.basalt mine")
    assert said.endswith("The model server reads the change after its next restart.") and ran == [] and agent._hub.restart_due
    blocks = pages.build(agent, None, folder, "hub")
    assert any(row.actions and row.actions[0].run == "/hub restart" for block in blocks for row in block.rows)
    agent.confirmer = _Answers("hub_restart")
    assert commands.run_text_command(agent, "/hub restart") == "The model server was restarted." and not agent._hub.restart_due


def test_a_models_context_is_changed_after_a_yes_then_the_restart(server) -> None:
    from abel_core import commands, hub_config, menus

    agent, config, folder, ran = server
    agent.confirmer = _Answers()
    assert commands.run_text_command(agent, "/hub context old 131072") == "Nothing was changed."
    assert config.read_text() == CONFIG and ran == []
    shown = dict(agent.confirmer.requests[0].details)
    assert shown["Context"] == "4,096 → 131,072 tokens" and "graphics memory" in shown["Note"] and shown["Config file"] == str(config)
    agent.confirmer = _Answers("hub_context", "hub_restart")
    said = commands.run_text_command(agent, "/hub context old 131072")
    assert said == "old has a context of 131,072 tokens in the model server's config file. The model server was restarted."
    assert hub_config.models(config.read_text())[0]["max-context"] == 131072 and ran == [["systemctl", "--user", "restart", "models.service"]]
    assert ("hub_context", {"alias": "old", "old": 4096, "new": 131072, "outcome": "done"}) in [(e, {k: v for k, v in d.items() if k != "backup"}) for e, d in agent.audit.events]
    assert "from 2,048" in commands.run_text_command(agent, "/hub context old lots")
    assert "no model named" in commands.run_text_command(agent, "/hub context nosuch 65536")
    sizes = menus.menu(agent, "/hub context old")
    assert sizes.title == "CONTEXT · old" and [i.run for i in sizes.items] == [f"/hub context old {n}" for n in hub_config.CONTEXT_SIZES]
    assert "now" in next(i.detail for i in sizes.items if i.run.endswith(" 131072"))


def test_what_install_refuses_before_asking(server) -> None:
    from abel_core import commands

    agent, config, folder, ran = server
    agent.confirmer = _Answers("hub_install", "hub_restart")
    for line, why in (("/hub install missing.basalt", "not in the models folder"), ("/hub install ../server.json", "plain file name"),
                      ("/hub install New-NVFP4.basalt old", "already has a model named old"), ("/hub install New-NVFP4.basalt Bad/Name", "lower-case"),
                      ("/hub install old-NVFP4.basalt again", "already lists that file")):  # fmt: skip
        assert why in commands.run_text_command(agent, line), line
    config.write_text("{ not a config")
    assert "left alone" in commands.run_text_command(agent, "/hub install New-NVFP4.basalt")
    assert agent.confirmer.requests == [] and ran == [] and config.read_text() == "{ not a config"
    agent.policy.model_config = None
    said = commands.run_text_command(agent, "/hub install New-NVFP4.basalt")
    assert said.startswith("No config file is set") and '"alias": "new-nvfp4"' in said and agent.confirmer.requests == []


def test_remove_takes_the_entry_out_and_trashes_only_a_pack_of_the_models_folder(server, tmp_path: Path) -> None:
    from abel_core import commands, hub_config

    agent, config, folder, ran = server
    agent.confirmer = _Answers("hub_remove")
    said = commands.run_text_command(agent, "/hub remove old")
    assert said.startswith("old is out of the model server's config file; its file is in the trash.") and hub_config.models(config.read_text()) == []
    assert ran == [["gio", "trash", "--", str(folder / "old-NVFP4.basalt")]] and agent._hub.restart_due
    assert dict(agent.confirmer.requests[0].details)["The file"] == "moved to the trash, not deleted"
    assert "no model named old" in commands.run_text_command(agent, "/hub remove old")
    # An entry whose file is somewhere else: the entry goes, the file is never touched.
    outside = tmp_path / "elsewhere.basalt"
    outside.write_bytes(b"x")
    config.write_text(CONFIG.replace("models/old-NVFP4.basalt", str(outside)))
    ran.clear()
    commands.run_text_command(agent, "/hub remove old")
    asked = [r for r in agent.confirmer.requests if r.action == "hub_remove"][-1]
    assert ran == [] and outside.exists() and dict(asked.details)["The file"] == "left where it is"
    agent.policy.model_unit = None
    agent.confirmer = _Answers()
    assert commands.run_text_command(agent, "/hub restart").startswith("No service is set") and agent.confirmer.requests == []


def test_the_page_offers_install_for_a_new_pack_and_remove_for_one_on_the_server(server) -> None:
    from abel_core import pages

    agent, config, folder, _ = server
    rows = pages.build(agent, None, folder, "hub")[-1].rows
    assert [(row.text, [a.run for a in row.actions]) for row in rows] == [
        ("New-NVFP4.basalt", ["/hub install New-NVFP4.basalt", "/hub install New-NVFP4.basalt "]), ("old-NVFP4.basalt", ["/hub remove old"])]
    assert "on the server as old" in rows[1].note
    config.write_text("broken")
    blocks = pages.build(agent, None, folder, "hub")
    assert any("cannot be read" in block.text for block in blocks) and all(not row.actions for row in blocks[-1].rows)


def test_a_finished_download_says_what_comes_next_and_an_old_problem_is_not_repeated(server) -> None:
    from abel_core import commands, pages

    agent, config, folder, _ = server
    agent._hub.progress = hub.Progress("maker/New", "New-NVFP4.basalt", 3, done=3, state="done")
    first = pages.build(agent, None, folder, "hub")[0]
    assert first.title == "Downloaded" and first.rows[0].actions[0].run == "/hub install New-NVFP4.basalt"
    agent._hub.progress = hub.Progress("maker/Old", "old-NVFP4.basalt", 3, done=3, state="done")  # already on the server
    assert pages.build(agent, None, folder, "hub")[0].title != "Downloaded"
    agent._hub.problem = "No models folder is set."
    commands.run_text_command(agent, "/hub back")
    assert agent._hub.problem == ""


def test_settings_that_name_a_place_offer_the_file_window() -> None:
    from abel_core import pages, settings

    assert set(pages.CHOSEN) <= {spec.id for spec in settings._POLICY_SPECS}  # every one is a real setting
    assert pages.CHOSEN["assistant.models_folder"] == "folder" and pages.CHOSEN["assistant.model_config"] == "file"


# --- after the review


def test_the_real_site_s_check_is_not_switched_off_and_no_proxy_is_used(monkeypatch) -> None:
    import urllib.request

    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    with pytest.raises(HubError, match="not the site's"):
        Hub(None)._open("https://example.org/x")  # refused before anything is sent
    handlers = [h for h in hub.opener().handlers if isinstance(h, urllib.request.ProxyHandler)]
    assert all(not h.proxies for h in handlers)
    for odd in ("https://evil.com%2f.hf.co/x", "https://evil.com\\.huggingface.co/x", "https://a b.hf.co/x", "https://x;y.hf.co/"):
        assert not hub.allowed(odd), odd


def test_a_key_is_caught_before_the_search_text_is_cut(site: str, models: Path) -> None:
    with pytest.raises(HubError, match="not sent"):
        Hub(models, site=site).search("word " * 13 + "sk-ant-api03-" + "A" * 40)
    assert Site.asked == []


def test_how_a_download_ended_is_written_down(site: str, models: Path) -> None:
    events = []
    the = Hub(models, site=site, log=lambda event, **fields: events.append((event, fields)))
    run(the, "tiny-MXFP8.basalt")
    assert events[-1][0] == "hub_download" and events[-1][1]["outcome"] == "failed" and events[-1][1]["why"] == "wrong_hash"
    run(the)
    assert events[-1][1]["outcome"] == "done" and events[-1][1]["sha256"] == SHA and not the.running()


def test_a_file_that_appears_under_the_name_is_never_written_over(site: str, models: Path, monkeypatch) -> None:
    the = Hub(models, site=site)
    repo, pack, _ = the.check("maker/Tiny-Basalt", "tiny-NVFP4.basalt")
    (models / "tiny-NVFP4.basalt").write_bytes(b"somebody else's")
    the.start(repo, pack)
    the.wait()
    assert the.progress.state == "failed" and "appeared" in the.progress.problem and the.progress.code == "name_taken"
    assert (models / "tiny-NVFP4.basalt").read_bytes() == b"somebody else's" and the.leftovers() == [("tiny-NVFP4.basalt", len(BODY))]


def test_links_in_the_models_folder_are_never_written_through(site: str, models: Path, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_bytes(b"precious")
    (models / ".partial").mkdir()
    (models / ".partial" / "tiny-NVFP4.basalt.part").symlink_to(victim)
    the = Hub(models, site=site)
    assert run(the).state == "done" and victim.read_bytes() == b"precious"
    (models / "tiny-NVFP4.basalt").unlink()
    (models / ".partial").rmdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (models / ".partial").symlink_to(elsewhere)
    done = run(the)
    assert done.state == "failed" and "not a plain folder" in done.problem and list(elsewhere.iterdir()) == []


def test_remove_leaves_a_file_that_another_model_still_uses(server) -> None:
    from abel_core import commands

    agent, config, folder, ran = server
    config.write_text(CONFIG.replace("    }\n  ]", '    },\n    { "model": "models/old-NVFP4.basalt", "alias": "old-long", "max-context": 8192 }\n  ]'))
    agent.confirmer = _Answers("hub_remove")
    said = commands.run_text_command(agent, "/hub remove old")
    assert "its file was left where it is" in said and ran == [] and (folder / "old-NVFP4.basalt").exists()
    assert "another model on the server uses it" in dict(agent.confirmer.requests[0].details)["The file"]


# --- the hub round after the review


def test_the_list_can_leave_out_what_does_not_run_here(site: str, models: Path, monkeypatch) -> None:
    from abel_core import commands, pages

    small = Machine(vram_mb=16303, ram_mb=31956)
    agent = _Agent(Hub(models, machine=lambda: small, site=site))
    _hub_for(agent, monkeypatch)
    commands.run_text_command(agent, "/hub search tiny")
    monkeypatch.setattr(hub, "fit", lambda size, machine: hub.Fit("too_large", "too large"))
    listed = lambda: next(block for block in pages.build(agent, None, models, "hub") if block.title.startswith("Found for"))  # noqa: E731
    assert len(listed().rows) == 2
    assert commands.run_text_command(agent, "/hub fits on") == "The list shows only what runs on this machine."
    blocks = pages.build(agent, None, models, "hub")
    assert listed().rows == () and "try the next one" in listed().text
    assert any(row.note == "2 left out on this page" and row.actions[0].run == "/hub fits off" for block in blocks for row in block.rows)
    commands.run_text_command(agent, "/hub fits off")
    assert len(listed().rows) == 2 and commands.run_text_command(agent, "/hub fits maybe").startswith("Usage")


def test_a_model_without_a_brain_offers_one_and_a_private_place_is_refused(server) -> None:
    from types import SimpleNamespace

    from abel_core import commands, pages
    from abel_core.permissions import PathDenied

    agent, config, folder, ran = server
    local = SimpleNamespace(kind="tools", location="local", url="http://127.0.0.1:8080/v1", model="other")
    agent.session = SimpleNamespace(brains=SimpleNamespace(all={"local": local}))
    row = pages.build(agent, None, folder, "hub")[-1].rows[1]
    assert [a.run for a in row.actions] == ["/brain add --kind tools --url http://127.0.0.1:8080/v1 --model old ", "/hub remove old"]
    local.model = "old"
    assert [a.run for a in pages.build(agent, None, folder, "hub")[-1].rows[1].actions] == ["/hub remove old"]

    def check(path):
        if str(path) == str(config):
            raise PathDenied("denied_path")
        return path

    agent.policy.check_read = check
    agent.confirmer = _Answers("hub_install", "hub_remove", "hub_restart")
    for line in ("/hub install New-NVFP4.basalt", "/hub remove old"):
        assert "one of your private ones" in commands.run_text_command(agent, line)
    assert agent.confirmer.requests == [] and config.read_text() == CONFIG and ran == []
