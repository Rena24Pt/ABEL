"""Images given to her to look at: what counts as one, where it may come from, and how it arrives."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from abel_core import attachments
from abel_core.attachments import AttachError, Pending
from abel_core.permissions import Policy

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF" + b"\x10\x00\x00\x00" + b"WEBP" + b"\x00" * 64


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "Pictures").mkdir(parents=True)
    (home / "Vault").mkdir()
    (home / ".ssh").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[local_only]\npaths = ["~/Vault"]\n')
    return Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


def test_an_image_is_known_by_its_first_bytes_not_by_its_name() -> None:
    assert attachments.check(PNG, "a.png").mime == "image/png"
    assert attachments.check(JPEG, "photo").mime == "image/jpeg"
    assert attachments.check(WEBP, "x.txt").mime == "image/webp"
    for bad in (b"", b"GIF89a" + b"\x00" * 64, b"<svg onload=alert(1)>", b"%PDF-1.7", b"RIFF" + b"\x00" * 4 + b"WAVE", b"\x89PNG"):
        with pytest.raises(AttachError) as error:
            attachments.check(bad, "picture.png")
        assert error.value.code == "not_an_image"
    with pytest.raises(AttachError) as big:
        attachments.check(PNG + b"\x00" * attachments.MAX_BYTES, "big.png")
    assert big.value.code == "too_big"


def test_it_goes_to_the_model_as_a_data_address_and_its_name_is_cleaned() -> None:
    image = attachments.check(PNG, "my\x1b[2J photo\n.png")
    assert image.data_url() == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert image.name == "my[2J photo .png" and image.source == "pasted"
    assert attachments.as_content("what is this?", [image]) == [
        {"type": "text", "text": "what is this?"},
        {"type": "image_url", "image_url": {"url": image.data_url()}},
    ]
    assert attachments.as_content("only words", []) == "only words"


def test_a_file_is_read_through_the_permission_engine(home: Path, policy: Policy) -> None:
    (home / "Pictures/cat.png").write_bytes(PNG)
    (home / "Vault/diagram.png").write_bytes(PNG)
    (home / ".ssh/id.png").write_bytes(PNG)
    (home / "Pictures/notes.txt").write_text("not a picture")
    (home / "Pictures/link.png").symlink_to(home / ".ssh/id.png")
    image = attachments.from_path(policy, "~/Pictures/cat.png")
    assert (image.name, image.mime, image.source) == ("cat.png", "image/png", str(home / "Pictures/cat.png"))
    assert attachments.from_path(policy, "~/Vault/diagram.png").local_only is True and image.local_only is False
    for path, code in [("~/Pictures/notes.txt", "not_an_image"), ("~/Pictures/none.png", "not_found"), ("~/Pictures", "not_an_image")]:
        with pytest.raises(AttachError) as error:
            attachments.from_path(policy, path)
        assert error.value.code == code, path
    for path in ["~/.ssh/id.png", "~/Pictures/link.png", "/etc/shadow", "~/Pictures/../.ssh/id.png"]:  # the private places, however they are reached
        with pytest.raises(AttachError) as error:
            attachments.from_path(policy, path)
        assert error.value.code not in ("not_an_image", "not_found", "too_big"), (path, error.value.code)


def test_a_local_only_file_cannot_go_to_a_brain_on_another_machine(home: Path, policy: Policy) -> None:
    (home / "Vault/diagram.png").write_bytes(PNG)
    (home / "Pictures/cat.png").write_bytes(PNG)
    private, plain, pasted = attachments.from_path(policy, "~/Vault/diagram.png"), attachments.from_path(policy, "~/Pictures/cat.png"), attachments.check(PNG, "pasted image")
    assert attachments.may_leave([plain, pasted], opens_local_only=False) is None
    assert "diagram.png" in attachments.may_leave([plain, private], opens_local_only=False)
    assert attachments.may_leave([private], opens_local_only=True) is None  # a brain the owner opened the vault to


def test_a_pasted_image_arrives_in_parts_and_is_checked_whole() -> None:
    pending = Pending()
    data = base64.b64encode(PNG).decode()
    assert pending.part("a", 0, False, data[:40]) is None
    done = pending.part("a", 1, True, data[40:])
    assert done is not None and done.data == PNG and done.name == "pasted image"
    assert pending.open == {}  # nothing is kept of a finished paste
    for bad in [("b", 1, False, "AAAA"), ("c", 0, False, "not base64 !!"), ("d", 0, True, base64.b64encode(b"text").decode())]:
        with pytest.raises(AttachError):
            Pending().part(*bad)  # out of order; not base64; not an image


def test_a_paste_cannot_grow_without_end_or_run_many_at_once() -> None:
    pending = Pending()
    chunk = base64.b64encode(b"\x00" * 30000).decode()
    first = base64.b64encode(PNG[:30]).decode()
    pending.part("big", 0, False, first)
    with pytest.raises(AttachError) as error:
        for index in range(1, 400):
            pending.part("big", index, False, chunk)
    assert error.value.code == "too_big" and "big" not in pending.open  # dropped, not kept half
    for name in "abcde":
        try:
            pending.part(name, 0, False, first)
        except AttachError as exc:
            assert exc.code == "too_many"
    assert len(pending.open) <= attachments.MAX_OPEN_PASTES


# --- through the agent and the socket ---------------------------------------------------------------

BRAINS = """
[defaults]
chat = "main"

[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.eyes]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
images = true

[brains.blind]
kind = "tools"
url = "https://other.example.org/v1"
location = "remote"
"""


def agent_on(tmp_path: Path, policy: Policy, brain: str, *, answer=True, ask: str | None = None):
    from fakes import FakeLLM, text
    from abel_core.audit import AuditLog
    from abel_core.brains import Brains
    from abel_core.context import Context
    from abel_core.session import Session
    from test_remote_brains import Recorder

    made = {}

    def llm_for(b):
        made[b.name] = FakeLLM(*(text(f"seen by {b.name}") for _ in range(8)))
        return made[b.name]

    path = tmp_path / "brains.toml"
    path.write_text(BRAINS if ask is None else BRAINS.replace('images = true', f'images = true\nask = "{ask}"'))
    s = Session(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"), brains=Brains.load(config_path=path, env={}), context=Context(), llm_factory=llm_for)
    agent = s.agent()
    agent.confirmer = Recorder(True)
    if brain != "main":
        s.switch(agent, brain)
    recorder = Recorder(answer)
    agent.confirmer = recorder
    return agent, made, recorder


def last_user_content(llm):
    return [m for m in llm.calls[-1]["messages"] if m["role"] == "user"][-1]["content"]


def test_an_image_goes_to_a_seeing_brain_after_a_yes_that_names_it(tmp_path, policy) -> None:
    agent, made, recorder = agent_on(tmp_path, policy, "eyes")
    agent.pending_images = [attachments.check(PNG, "screenshot.png")]
    assert agent.handle("what is this?").text == "seen by eyes"
    (request,) = recorder.requests
    shown = dict(request.details)
    assert request.level.value == "cloud" and request.summary == "Send this image to eyes?"
    assert shown["Where"] == "another machine: models.example.org" and shown["Image 1"] == "screenshot.png (1 KB)"
    content = last_user_content(made["eyes"])
    assert content[0] == {"type": "text", "text": "what is this?"} and content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    log = (tmp_path / "audit.jsonl").read_text()
    assert '"images_sent"' in log and "base64" not in log and '"asked":true' in log


def test_without_a_yes_nothing_is_sent_at_all(tmp_path, policy) -> None:
    agent, made, recorder = agent_on(tmp_path, policy, "eyes", answer=False)
    agent.pending_images = [attachments.check(PNG, "screenshot.png")]
    reply = agent.handle("what is this?")
    assert reply.error_code == "declined" and made["eyes"].calls == [] and agent.pending_images == []


def test_a_brain_that_cannot_see_is_not_sent_images(tmp_path, policy) -> None:
    for brain in ("main", "blind"):
        folder = tmp_path / brain
        folder.mkdir()
        agent, made, recorder = agent_on(folder, policy, brain)
        agent.pending_images = [attachments.check(PNG, "screenshot.png")]
        reply = agent.handle("what is this?")
        assert reply.error_code == "no_images" and made[brain].calls == [] and recorder.requests == []


def test_a_local_only_image_stays_here(tmp_path, policy, home) -> None:
    (home / "Vault/diagram.png").write_bytes(PNG)
    agent, made, recorder = agent_on(tmp_path, policy, "eyes")
    agent.pending_images = [attachments.from_path(policy, "~/Vault/diagram.png")]
    reply = agent.handle("explain this diagram")
    assert reply.error_code == "local_only" and "diagram.png" in reply.text and made["eyes"].calls == [] and recorder.requests == []


def test_he_still_sees_it_for_the_next_few_questions_and_asks_only_once(tmp_path, policy) -> None:
    agent, made, recorder = agent_on(tmp_path, policy, "eyes")
    agent.pending_images = [attachments.check(PNG, "screenshot.png")]
    agent.handle("what is this?")
    for _ in range(3):
        agent.handle("and the corner?")
        assert isinstance(last_user_content(made["eyes"]), list)
    agent.handle("one more")
    assert last_user_content(made["eyes"]) == "one more"  # after a few questions it no longer goes along
    assert len(recorder.requests) == 1
    agent.pending_images = [attachments.check(PNG, "again.png")]
    agent.reset()
    agent.handle("fresh start")
    assert last_user_content(made["eyes"]) == "fresh start"  # a new conversation carries no image


def test_a_trusted_brain_is_not_asked_and_at_most_four_go(tmp_path, policy) -> None:
    agent, made, recorder = agent_on(tmp_path, policy, "eyes", ask="never")
    agent.pending_images = [attachments.check(PNG, f"{n}.png") for n in range(7)]
    agent.handle("compare these")
    assert recorder.requests == [] and len(last_user_content(made["eyes"])) == 1 + attachments.MAX_IMAGES
    assert '"asked":false' in (tmp_path / "audit.jsonl").read_text()


from test_settings_ipc import world  # noqa: E402, F401  (the fixture)


def paste(her, data: bytes, paste_id: str = "p1", size: int = 30) -> None:
    parts = [data[i : i + size] for i in range(0, len(data), size)]  # cut as bytes; each part is encoded by itself
    for index, part in enumerate(parts):
        her.send({"type": "attach_part", "id": paste_id, "index": index, "last": index == len(parts) - 1, "data": base64.b64encode(part).decode()})


def test_a_pasted_image_waits_for_the_next_message_and_then_goes_with_it(world) -> None:  # noqa: F811
    from fakes import text

    w = world(text("I cannot see that."))
    paste(w.her, PNG)
    assert w.her.until("attached")["images"] == [{"name": "pasted image", "kb": 1}]
    assert w.server._attached and w.server.agent.pending_images == []
    w.her.send({"type": "user_message", "text": "what is this?"})
    assert w.her.until("attached")["images"] == []  # taken along: nothing waits any more
    # This brain does not see: nothing was sent to it, the images wait on for one that does, and she says so.
    assert w.her.until("attached")["images"] == [{"name": "pasted image", "kb": 1}] and len(w.server._attached) == 1
    reply = w.her.until("error")
    assert reply["code"] == "no_images" and "cannot look at images" in reply["message"]
    assert w.llm.calls == []


def test_attach_by_path_clear_and_what_is_refused(world) -> None:  # noqa: F811
    w = world()
    (w.home / "cat.png").write_bytes(PNG)
    (w.home / "notes.txt").write_text("words")
    w.her.send({"type": "command", "text": "/attach ~/cat.png"})
    assert w.her.until("attached")["images"] == [{"name": "cat.png", "kb": 1}]
    w.her.send({"type": "command", "text": '/attach "~/notes.txt"'})
    assert w.her.until("error")["code"] == "not_an_image"
    w.her.send({"type": "command", "text": "/attach ~/.ssh/id_ed25519"})
    assert w.her.until("error")["code"] not in ("not_an_image", "not_found")  # refused as private, not looked at
    for _ in range(3):
        w.her.send({"type": "command", "text": "/attach ~/cat.png"})
        w.her.until("attached")
    w.her.send({"type": "command", "text": "/attach ~/cat.png"})
    assert w.her.until("error")["code"] == "too_many"
    w.her.send({"type": "command", "text": "/attach clear"})
    assert w.her.until("attached")["images"] == []
    paste(w.her, b"not an image at all, only words that are long enough to count")
    assert w.her.until("error")["code"] == "not_an_image"
    w.her.send({"type": "attach_part", "id": "x", "index": 5, "last": False, "data": "AAAA"})
    assert w.her.until("error")["code"] == "bad_part"


def test_images_cannot_be_put_in_over_the_notice_socket(world) -> None:  # noqa: F811
    import json
    import socket

    w = world()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(w.tmp / "abel-notify.sock"))
        sock.sendall(json.dumps({"type": "attach_part", "id": "p", "index": 0, "last": True, "data": base64.b64encode(PNG).decode()}).encode() + b"\n")
        assert json.loads(sock.recv(65536).split(b"\n")[0])["type"] == "error"
    assert w.server._attached == []
