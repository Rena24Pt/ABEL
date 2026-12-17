"""The commands for saved chats and their folders: ``/save``, ``/chats``, ``/folder``.

They are the user's own commands: typed in the chat box (or picked from its menus), never offered
to a model. What may be stored, who may open what and what a folder may ask for are decided in
agent.py and chats.py; this module turns a line into those calls and says what was done.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from abel_core.brains import BrainError
from abel_core.chats import Chat, ChatsError
from abel_core.text import sanitize

if TYPE_CHECKING:
    from abel_core.agent import Agent

USAGE = """\
Usage (saved chats):
  /save [TITLE]                  keep this conversation (and every turn after); with a title, name it
  /chats                         list the saved chats and folders
  /chats open N                  continue chat N
  /chats new [FOLDER]            a new conversation: in that folder, or a plain one
  /chats rename N TITLE
  /chats move N FOLDER           or: /chats move N unsorted
  /chats delete N sure           for good (without "sure" it says which chat first)
  /folder                        list the folders
  /folder add NAME               a name is one word
  /folder rename NAME NEW
  /folder delete NAME            its chats become unsorted
  /folder brain NAME BRAIN       or: /folder brain NAME none
  /folder instructions NAME TEXT or: /folder instructions NAME none"""

NOT_SET_UP = "Saved chats are not set up here."


def _number(word: str) -> int | None:
    return int(word) if word.isascii() and word.isdigit() and len(word) <= 9 else None


def _named(chat: Chat) -> str:
    return f"chat {chat.id} ({chat.title})"


def _line(chat: Chat) -> str:
    turns = f"{chat.turns} turn" + ("" if chat.turns == 1 else "s")
    marks = ", local-only" if chat.local_only else ""
    return f"{chat.id:>4}  {chat.title}  ({chat.updated}, {turns}{marks})"


def run(agent: Agent, line: str) -> str:
    """Carry out one ``/save``, ``/chats`` or ``/folder`` line and return what to say."""
    if agent.chats is None:
        return NOT_SET_UP
    word, _, rest = line.strip().partition(" ")
    rest = rest.strip()
    try:
        if word == "/save":
            return _save(agent, rest)
        if word == "/chats":
            return _chats(agent, rest)
        if word == "/folder":
            return _folder(agent, rest)
    except (ChatsError, BrainError) as exc:
        return sanitize(str(exc))
    return USAGE


def _save(agent: Agent, title: str) -> str:
    already = agent.saved is not None
    chat = agent.save_chat(title or None)
    if already:
        return sanitize(f"Renamed: this is {_named(chat)}." if title else f"This conversation is already saved, as {_named(chat)}.")
    return sanitize(f"Saved as {_named(chat)}. Every turn from now on is kept with it. Find it again with /chats.")


def _chats(agent: Agent, rest: str) -> str:
    store = agent.chats
    words = rest.split()
    if not words:
        loose, folders = store.chats(unsorted=True), store.folders()
        if not loose and not folders:
            return "There are no saved chats yet. /save keeps the conversation you are in."
        lines = [_line(chat) for chat in loose]
        for folder in folders:
            lines.append(f"{folder.name}/" + ("" if folder.chats else "  (empty)"))
            lines += ["  " + _line(chat) for chat in store.chats(folder.name)]
        lines.append("Continue one with /chats open N. Start one in a folder with /chats new FOLDER.")
        return sanitize("\n".join(lines))
    action, arguments = words[0], words[1:]
    if action == "new" and len(arguments) <= 1:
        if not arguments:
            agent.new_conversation()  # as /reset: back from a folder's own brain
            return "A new conversation. It is not saved unless you say /save."
        folder = agent.new_chat_in(arguments[0])
        brain = f" It uses the brain {folder.brain}." if folder.brain else ""
        return sanitize(f"A new chat in {folder.name}: it is saved from your first message.{brain}")
    number = _number(arguments[0]) if arguments else None
    if number is None:
        return USAGE
    if action == "open" and len(arguments) == 1:
        chat = agent.open_chat(number)
        where = f" in {chat.folder}" if chat.folder else ""
        away = ""
        if agent.off_machine:
            brain = agent.brain.name if agent.brain is not None else "the brain in use"
            away = f" It continues on {brain}, which is not on this machine: this chat's earlier turns are sent there as you go on."
        return sanitize(f"Continuing {_named(chat)}{where}: {chat.turns} turns so far.{away}")
    if action == "rename" and len(arguments) >= 2:
        chat = store.rename(number, rest.split(None, 2)[2])
        agent.audit.log("chat_renamed", chat=chat.id)
        if agent.saved is not None and agent.saved.id == chat.id:
            agent.saved = chat
        return sanitize(f"Renamed: {_named(chat)}.")
    if action == "move" and len(arguments) == 2:
        target = None if arguments[1] == "unsorted" else arguments[1]
        chat = store.move(number, target)
        agent.audit.log("chat_moved", chat=chat.id, folder=target)
        if agent.saved is not None and agent.saved.id == chat.id:
            # The open chat: its new folder's instructions apply from the next turn; a brain the folder
            # asks for applies the next time the chat is opened.
            agent.saved, agent.chat_folder = chat, store.folder(target) if target else None
        return sanitize(f"Moved {_named(chat)} to {target or 'unsorted'}.")
    if action == "delete" and len(arguments) == 1:
        chat = store.get(number)  # a typed number may be the wrong one: say which, and wait
        return sanitize(f"That deletes chat {chat.id} ({chat.title}, {chat.turns} turn{'' if chat.turns == 1 else 's'}) for good. To go on: /chats delete {chat.id} sure")
    if action == "delete" and len(arguments) == 2 and arguments[1] == "sure":
        chat = store.delete(number)
        agent.audit.log("chat_deleted", chat=chat.id, turns=chat.turns)
        if agent.saved is not None and agent.saved.id == chat.id:
            agent.saved = agent.chat_folder = None
            return sanitize(f"Deleted chat {chat.id} ({chat.title}). That was this chat: what we say now is no longer being saved.")
        return sanitize(f"Deleted chat {chat.id} ({chat.title}).")
    return USAGE


def _folder(agent: Agent, rest: str) -> str:
    store = agent.chats
    words = rest.split()
    if not words:
        folders = store.folders()
        if not folders:
            return "There are no folders yet. Make one with /folder add NAME."
        lines = []
        for folder in folders:
            first = folder.instructions.splitlines()[0][:70] if folder.instructions else "no instructions"
            lines.append(f"{folder.name}  ({folder.chats} chats, brain: {folder.brain or 'the one in use'})  {first}")
        return sanitize("\n".join(lines))
    action, arguments = words[0], words[1:]
    if action == "add" and len(arguments) == 1:
        folder = store.add_folder(arguments[0])
        agent.audit.log("folder_added", folder=folder.name)
        return sanitize(f"Added the folder {folder.name}. Start a chat in it with /chats new {folder.name}.")
    if action == "rename" and len(arguments) == 2:
        folder = store.rename_folder(arguments[0], arguments[1])
        agent.audit.log("folder_changed", folder=folder.name, part="name")
        _refresh(agent, arguments[0], folder.name)
        return sanitize(f"The folder is now called {folder.name}.")
    if action == "delete" and len(arguments) == 1:
        moved = store.delete_folder(arguments[0])
        agent.audit.log("folder_deleted", folder=arguments[0], chats=moved)
        if agent.chat_folder is not None and agent.chat_folder.name == arguments[0]:
            agent.chat_folder = None
            if agent.saved is not None:
                agent.saved = store.get(agent.saved.id)
        return sanitize(f"Deleted the folder {arguments[0]}. Its {moved} chat{'' if moved == 1 else 's'} moved to unsorted.")
    if action == "brain" and len(arguments) == 2:
        name = None if arguments[1] == "none" else arguments[1]
        if name is not None:
            brain = agent.session.brains.all.get(name) if agent.session is not None else None
            if brain is None:
                return sanitize(f"There is no brain called {name}. /brain lists them.")
            if brain.kind != "tools":
                return sanitize(f"{name} is a cloud agent: you send it tasks with /cloud. A folder needs a brain you chat with.")
        folder = store.set_folder(arguments[0], brain=name)
        agent.audit.log("folder_changed", folder=folder.name, part="brain")
        _refresh(agent, folder.name, folder.name)
        return sanitize(f"Chats in {folder.name} use " + (f"the brain {name}." if name else "the brain in use, whichever that is."))
    if action == "instructions" and len(arguments) >= 2:
        text = rest.split(None, 2)[2]
        folder = store.set_folder(arguments[0], instructions=None if text.strip() == "none" else text)
        agent.audit.log("folder_changed", folder=folder.name, part="instructions")
        _refresh(agent, folder.name, folder.name)
        return sanitize(f"The instructions for {folder.name} are " + ("set." if folder.instructions else "cleared."))
    return USAGE


def _refresh(agent: Agent, was: str, now: str) -> None:
    """The folder of the open conversation changed: take its new name and instructions into use."""
    if agent.chat_folder is not None and agent.chat_folder.name == was:
        agent.chat_folder = agent.chats.folder(now)
        if agent.saved is not None:
            agent.saved = agent.chats.get(agent.saved.id)
