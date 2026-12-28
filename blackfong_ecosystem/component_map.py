"""One live map of O.B.E.O.S.: every project and built-in part, from obeos_ecosystem.toml.

D.A.I.S.E. gets the matching entry when a question names a part, describes one, or asks for all of them.
The file is read when it is needed, so an edit there is all it takes for her to know. For a project's finer
points she also gets the best passage from that project's own README and docs. Nothing else in the project
folders is opened, and nothing is written.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .config import paths
from .ecosystem_manifest import (
    MANIFEST_FILENAME,
    EcosystemManifestError,
    iter_ecosystem_projects,
    load_ecosystem_manifest,
)
from .project_docs import ProjectDocs, project_docs, word_pattern

logger = logging.getLogger(__name__)

_LONGEST_NAME = 3
# An everyday word is a component's name only between words like these: "what is the hub for", but not
# "a hub cap" or "3000 steps".
_BEFORE_A_NAME = frozenset(
    "is are does do can will about start starting run running open launch use using stop restart restarting "
    "explain describe called project app and or between reach see check on what who pair connect".split()
)
_AFTER_A_NAME = frozenset(
    "do does for is on run runs running start starts work works working project app port yet used use need needs "
    "have has handle handles and or up down online still show shows doing take takes record records".split()
)
_SKIPPED_BEFORE = frozenset("the our my blackfong obeos".split())
_NOT_THE_COMPONENT = frozenset("video game games movie movies film films comic comics".split())
_KINDS = frozenset("project part component piece module subsystem tool app program".split())
_THE_SYSTEM = frozenset("obeos ecosystem blackfong system our".split())
_ASKS_WHICH = frozenset("which what whats list name show all every many".split())
# These ask about the work, which the status board answers.
_ABOUT_THE_WORK = frozenset("working worked work focus priority next should finish finished today".split())
# Which lines of an entry a question needs. Every extra line is slower to read and easier to get wrong.
_ASKS_HOW = frozenset("start started run open launch use command commands how pair begin".split())
_ASKS_WHERE = frozenset("port address url link where reach connect page website browser".split())
_ASKS_TO_START = frozenset("start started run open launch begin restart".split())
_ABOUT_STARTING = re.compile(r"\b(?:re)?(?:start|open|run|launch|install)", re.IGNORECASE)
_ABOUT_REACHING = re.compile(r"\b(?:reach|address|port|browser|network|phone|http)", re.IGNORECASE)
_ASKS_PERMISSION = frozenset("approval approve permission allowed need needs safe automatically itself".split())
_ASKS_ABILITIES = frozenset("can able features feature abilities capabilities offline internet".split())
_ASKS_IF_LIVE = frozenset("running up down online offline live status alive".split())
# A question for the whole list may ask how finished things are, and nothing else.
_ABOUT_THE_LIST = frozenset("planned built ready made make makes ones names there".split())
_FILLER = frozenset(
    """a about all an and any are as at be by can could did do does each every for from get handle has have
    how i in is it its keep list look manage many me my name need of on one only or our part please should
    show so take tell that the their them there these they thing this to use used want was we were what
    when where which who why will with work would you your new obeos daise blackfong system ecosystem
    whats hows far restart start stop open run running""".split()
)


@dataclass(frozen=True)
class Component:
    id: str
    name: str
    names: Tuple[str, ...]
    everyday: Tuple[str, ...]
    entry: Dict[str, Any]
    folder: Optional[Path]

    @property
    def spoken_name(self) -> str:
        """A bare number does not read as a name, so 3000 becomes Project 3000."""
        return f"Project {self.name}" if self.name.isdigit() else self.name

    @property
    def planned_only(self) -> bool:
        return self.folder is not None and not self.entry.get("commands")


def _words(text: str) -> List[str]:
    text = re.sub(r"['\u2019]s\b", "", str(text or "").lower())
    return re.findall(r"[a-z0-9]+", re.sub(r"['\u2019.]", "", text))


def _joined(name: str) -> str:
    return "".join(_words(name))


def _singular(word: str) -> str:
    return word[:-1] if word.endswith("s") and len(word) > 3 and not word.endswith("ss") else word


def _sentences(text: str) -> List[str]:
    return re.split(r"(?<=[a-z0-9)]\.)\s+(?=[A-Z])", text.strip())


# Listed, not guessed from a final "s": "Brass siren for ships" does not open with a verb.
_OPENING_VERBS = frozenset(
    "Analyzes Archives Builds Checks Collects Connects Controls Converts Creates Detects Draws Finds Gives Handles "
    "Keeps Lets Manages Monitors Plays Provides Reads Records Reports Runs Saves Sends Serves Shows Stores Supplies "
    "Teaches Tracks Turns Watches Writes".split()
)


def _with_subject(description: str) -> str:
    """Turn "Checks the computer" into "It checks the computer".

    Without a subject the small model does not take the sentence to be about the name before it: asked what
    Max Payne does, it called him a game in 7 of 8 tries. With one it was right in 8 of 8.
    """
    first, _, rest = description.partition(" ")
    if first in {"A", "An", "The"}:
        return f"It is {first.lower()} {rest}"
    if first in _OPENING_VERBS and rest:
        return f"It {first.lower()} {rest}"
    return description


def _same_word(one: str, other: str) -> bool:
    """Whether two words are forms of one: scaffold and scaffolder, diagnoses and diagnostics."""
    one, other = _singular(one), _singular(other)
    shared = len(os.path.commonprefix([one, other]))
    longest = max(len(one), len(other))
    shortest = min(len(one), len(other))
    return shared == longest or (shared == shortest and (shared >= 4 or shared == 3 and longest <= 4)) or (
        shared >= 5 and shared * 10 >= longest * 6
    )


def _says_something(word: str) -> bool:
    return len(word) > 2 and not {word, _singular(word)} & (_FILLER | _KINDS)


def _readable(items: List[Any]) -> str:
    return ", ".join(str(item).replace("_", " ") for item in items)


class ComponentMap:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._docs: Dict[Path, ProjectDocs] = {}

    def components(self) -> List[Component]:
        try:
            projects = iter_ecosystem_projects(self.root)
            parts = load_ecosystem_manifest(self.root).get("parts") or []
        except (EcosystemManifestError, OSError, ValueError) as exc:
            logger.warning("component_map_unreadable error=%s", exc)
            return []
        found = [self._component(entry, folder=Path(entry["resolved_path"])) for entry in projects]
        found += [self._component(entry, folder=None) for entry in parts if isinstance(entry, dict)]
        return found

    @staticmethod
    def _component(entry: Dict[str, Any], *, folder: Optional[Path]) -> Component:
        name = str(entry.get("name") or (entry.get("knowledge") or {}).get("series") or entry.get("id") or "")
        names = {_joined(item) for item in [name, entry.get("id"), *(entry.get("aliases") or [])]} - {""}
        everyday = {_joined(item) for item in entry.get("everyday_names") or []}
        return Component(
            str(entry.get("id") or name), name, tuple(sorted(names)), tuple(sorted(everyday)), entry, folder
        )

    def named_in(self, query: str) -> List[Component]:
        """The components this message calls by name, in the order it names them."""
        found, _ = self._named(_words(query), self.components())
        return found

    @staticmethod
    def _named(words: List[str], components: List[Component]) -> Tuple[List[Component], set[int]]:
        by_name = {name: component for component in components for name in component.names}
        found: List[Component] = []
        used: set[int] = set()
        start = 0
        while start < len(words):
            for length in range(min(_LONGEST_NAME, len(words) - start), 0, -1):
                name = "".join(words[start : start + length])
                component = by_name.get(name)
                if component is None:
                    continue
                after = words[start + length] if start + length < len(words) else ""
                if after in _NOT_THE_COMPONENT:
                    continue
                if name in component.everyday:
                    before = [word for word in words[:start] if word not in _SKIPPED_BEFORE]
                    if (before and before[-1] not in _BEFORE_A_NAME) or (after and after not in _AFTER_A_NAME):
                        continue
                if component not in found:
                    found.append(component)
                used.update(range(start, start + length))
                start += length - 1
                break
            start += 1
        return found, used

    def find(self, query: str) -> Optional[Dict[str, str]]:
        """What the map says about this question, or None when it is not about the system's parts."""
        words = _words(query)
        components = self.components()
        if not words or not components:
            return None
        named, used = self._named(words, components)
        subjects = [word for index, word in enumerate(words) if index not in used and _says_something(word)]
        if named:
            text = "\n".join(self._answer_card(component, words, subjects) for component in named[:2])
            detail = self._detail(named[0], subjects, set(words)) if len(named) == 1 else None
            if detail:
                text += f"\nFrom {detail['path']}, \"{detail['title']}\": {detail['text']}"
            if _ASKS_IF_LIVE & set(words):
                text += "\nThis map does not say what is running right now. That has not been checked."
            return self._found(" and ".join(component.name for component in named[:2]), text)

        asked = {*words, *map(_singular, words)}
        if not asked & _ASKS_WHICH or _ABOUT_THE_WORK & set(words):
            return None
        about_the_system = bool(asked & _THE_SYSTEM)
        if not asked & _KINDS and not {"we", "use"} <= asked:
            return None
        several = any(_singular(word) in _KINDS and word.endswith("s") for word in words)
        if about_the_system and several and set(subjects) <= _ABOUT_THE_LIST:
            return self._found("Everything in O.B.E.O.S.", self._overview(components, asked))
        described = self._described_by(subjects, components, ours=about_the_system or "we" in asked)
        if not described:
            return None
        # Told only what the match does, the small model invents a name for it, such as "the Vision component".
        names = " and ".join(component.spoken_name for component in described)
        text = f"The answer is {names}. Say that name.\n" + "\n".join(
            # "What do we use to..." asks for the name, not for how to run it.
            self._answer_card(component, [word for word in words if word != "use"], []) for component in described
        )
        return self._found(" and ".join(component.name for component in described), text)

    @staticmethod
    def _found(title: str, text: str) -> Dict[str, str]:
        return {"path": MANIFEST_FILENAME, "title": title, "text": text}

    @staticmethod
    def _described_by(subjects: List[str], components: List[Component], *, ours: bool) -> List[Component]:
        """The components whose own description covers what the question asks for.

        Half of it is enough when the question says it is about this system. Otherwise one shared word
        would be a coincidence, so it takes more.
        """
        if not subjects:
            return []
        scores = []
        for component in components:
            entry = component.entry
            described = _words(
                " ".join(
                    [str(entry.get("description") or "")]
                    + [_readable(entry.get(key) or []) for key in ("roles", "offline_capabilities", "online_capabilities")]
                )
            )
            scores.append(sum(any(_same_word(word, other) for other in described) for word in subjects))
        best = max(scores)
        enough = best * 2 >= len(subjects) if ours else best >= 2 and best * 2 > len(subjects)
        if best == 0 or not enough:
            return []
        matches = [component for component, score in zip(components, scores) if score == best]
        matches = [component for component in matches if not component.planned_only] or matches
        return matches if len(matches) <= 2 else []

    def _detail(self, component: Component, subjects: List[str], asked: set[str]) -> Optional[Dict[str, str]]:
        """A passage from the component's own documents, when the question goes past the map entry."""
        known = _words(self._card(component))
        beyond = [
            word for word in subjects
            if word not in _ASKS_WHERE and not any(_same_word(word, other) for other in known)
        ]
        if component.folder is None and "restart" in asked:
            beyond.append("restart")
        if not beyond:
            return None
        if component.folder is None:
            found = project_docs.find([*_words(component.name)[-1:], *beyond])
            return found if found and any(word_pattern(word).search(found["text"]) for word in beyond) else None
        docs = self._docs.setdefault(component.folder, ProjectDocs(component.folder))
        found = docs.find(beyond, one_word_is_enough=True)
        return {**found, "path": f"{component.folder.name}/{found['path']}"} if found else None

    def _answer_card(self, component: Component, words: List[str], subjects: List[str]) -> str:
        """The lines that answer the question, or the whole entry when it asks about something in the rest."""
        short, full = self._card(component, words), self._card(component)
        told, known = _words(short), _words(full)
        left_out = any(
            any(_same_word(word, other) for other in known) and not any(_same_word(word, other) for other in told)
            for word in subjects
        )
        return full if left_out else short

    @staticmethod
    def _card(component: Component, words: Optional[List[str]] = None) -> str:
        """The entry in plain sentences. Given a question's words, only the lines that question needs."""
        entry = component.entry
        policy = entry.get("launch_policy") or {}
        asked = {*(words or []), *map(_singular, words or [])}  # "what starts the hub" asks about start
        everything = words is None
        how = everything or bool(asked & _ASKS_HOW)
        permission = how or bool(asked & _ASKS_PERMISSION)
        where = everything or bool(asked & _ASKS_WHERE)
        to_start = not everything and bool(asked & _ASKS_TO_START)
        abilities_asked = everything or bool(asked & _ASKS_ABILITIES) or words[-1] == "do"
        kind = "one of the projects in" if component.folder is not None else "a built-in part of"
        name = component.spoken_name[:1].upper() + component.spoken_name[1:]
        # Asked "does it need my approval", the small model answers "No, it needs your approval" without this.
        needs_approval = bool(policy.get("approval_required")) and not component.planned_only
        lines = []
        if needs_approval and asked & _ASKS_PERMISSION:
            lines.append("Does it need the operator's approval? Yes.")
        description = str(entry.get("description") or "")
        if to_start:
            description = _sentences(description)[0]
        lines += [f"{name} is {kind} O.B.E.O.S. {_with_subject(description)}".strip()]
        if component.planned_only:
            lines.append("Status: planned only. It cannot be run yet; there are only design documents.")
        abilities = [*(entry.get("offline_capabilities") or []), *(entry.get("online_capabilities") or [])]
        if abilities and abilities_asked and not component.planned_only:
            lines.append(f"It can do: {_readable(abilities)}.")
        commands = [item for item in entry.get("commands") or [] if isinstance(item, dict) and item.get("command")]
        if not how:
            commands = []
        starts = [item for item in commands if item.get("mode") == "long_running"]
        if starts:
            lines.append(f"Command to start it: {starts[0]['command']}")
        others = [f"{item['command']}" for item in commands if item not in starts[:1]]
        if others and not (to_start and starts):
            lines.append(f"{'Other commands' if starts else 'Commands'}: {'; '.join(others)}")
        for port in (entry.get("ports") or []) if where or (how and not (to_start and starts)) else []:
            lines.append(f"Port {port.get('port')}, at {port.get('protocol')}://{port.get('bind')}:{port.get('port')}")
        if policy and permission and not component.planned_only:
            lines.append(
                "It is started by hand"
                + (", and starting it needs the operator's approval." if needs_approval else ".")
            )
        notes = str(entry.get("notes") or ("" if component.planned_only else policy.get("notes")) or "")
        if not everything and not asked & _ASKS_PERMISSION and (to_start or where):
            # Only the sentences about starting it, or about reaching it.
            wanted = [pattern for pattern, on in ((_ABOUT_STARTING, to_start), (_ABOUT_REACHING, where)) if on]
            notes = " ".join(
                sentence for sentence in _sentences(str(entry.get("notes") or ""))
                if any(pattern.search(sentence) for pattern in wanted)
            )
        if notes and (permission or where):
            lines.append(notes)
        return "\n".join(lines)

    @staticmethod
    def _overview(components: List[Component], asked: Set[str]) -> str:
        projects = [component for component in components if component.folder is not None]
        parts = [component for component in components if component.folder is None]

        def line(component: Component) -> str:
            role = (component.entry.get("roles") or [""])[0]
            return f"{component.name} ({str(role).replace('_', ' ')})"

        ready = [line(component) for component in projects if not component.planned_only]
        planned = [line(component) for component in projects if component.planned_only]
        text = f"O.B.E.O.S. has {len(projects)} projects."
        if planned and "planned" in asked:
            return f"{text}\nPlanned only, nothing to run yet: {', '.join(planned)}. The others are built."
        text += f"\nBuilt: {', '.join(ready)}."
        if planned:
            text += f"\nPlanned only, nothing to run yet: {', '.join(planned)}."
        if parts and ("project" not in asked or asked & (_KINDS - {"project"})):
            text += "\nBuilt-in parts: " + ", ".join(component.name for component in parts) + "."
        return text


component_map = ComponentMap(paths.root)
