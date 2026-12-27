"""Live reader for the project's own documents.

D.A.I.S.E. reads these files when a question needs them, so editing a document is all it takes for her
to know the change. Nothing is copied into an index that could go stale.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .config import paths

logger = logging.getLogger(__name__)

BOARD_PATH = "docs/STATUS-BOARD.md"
_OPEN_WORK_HEADING = "open threads"
# Generated or historical records: they mention everything and explain nothing.
_SKIPPED_NAMES = re.compile(r"^(?:release-|daise-conversation-audit|next-patch)", re.IGNORECASE)
_HEADING = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*#*$")
_NUMBERED = re.compile(r"^\d+\.\s+(?P<text>.+)$")
# Box-drawing characters cost a token each and mean nothing to the model.
_DIAGRAM = re.compile("[\u2500-\u257f]")
# Page furniture: HTML, badges, images and rows of jump links.
_FURNITURE = re.compile(r"^\s*(?:<|\[?!\[|-{3,}\s*$|\[[^\]]+\]\(#.*\]\(#)")
_MIN_COVERAGE = 0.6


@dataclass(frozen=True)
class DocSection:
    path: str
    title: str
    text: str


def plain_text(markdown: str) -> str:
    """Drop the markup a small model would otherwise copy into its reply."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", markdown)
    text = re.sub(r"[*`]+", "", text)
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence = max(cut.rfind(". "), cut.rfind("; "))
    return cut[: sentence + 1] if sentence > limit // 2 else cut.rsplit(" ", 1)[0] + "..."


def _split_sections(path: str, content: str) -> List[DocSection]:
    sections: List[DocSection] = []
    title = Path(path).stem.replace("-", " ")
    lines: List[str] = []
    fenced = False

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            sections.append(DocSection(path, title, body))
        lines.clear()

    for line in content.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        heading = None if fenced else _HEADING.match(line)
        if fenced and _DIAGRAM.search(line) or not fenced and _FURNITURE.match(line):
            continue
        if heading:
            flush()
            title = plain_text(heading.group("title"))
        else:
            lines.append(line)
    flush()
    return sections


def word_pattern(word: str) -> re.Pattern[str]:
    """The word in its usual endings, or opening a joined name such as EarthGlass.

    Any longer word would let "car" find "carry" and "planes" find "planetary".
    """
    if word.isdigit():
        return re.compile(rf"\b{word}\b")
    # A trailing plural should not hide a match in either direction.
    stem = word[:-1] if word.endswith("s") and len(word) > 3 else word
    endings = rf"(?:e?s|ly|{re.escape(stem[-1])}?(?:e?d|ing|e?rs?))?\b"  # "scan" also finds "scanned"
    return re.compile(rf"\b{re.escape(stem)}(?:{endings}|(?=(?-i:[A-Z][a-z])))", re.IGNORECASE)


def _is_name(pattern: re.Pattern[str], sections: Sequence[DocSection]) -> bool:
    """Whether the documents only ever write this word capitalized, as they do a project's name."""
    uses = [match for section in sections for match in pattern.findall(section.text)]
    return len(uses) >= 2 and all(use[0].isupper() for use in uses)


class ProjectDocs:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._cache: Dict[Path, Tuple[Tuple[int, int], List[DocSection]]] = {}
        self._lock = threading.Lock()

    def _files(self) -> List[Path]:
        files = [self.root / "README.md", *sorted((self.root / "docs").glob("*.md"))]
        return [path for path in files if path.is_file() and not _SKIPPED_NAMES.match(path.name)]

    def _read(self, path: Path) -> List[DocSection]:
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            with self._lock:
                cached = self._cache.get(path)
            if cached and cached[0] == stamp:
                return cached[1]
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            logger.warning("project_doc_unreadable path=%s", path)
            return []
        sections = _split_sections(path.relative_to(self.root).as_posix(), content)
        with self._lock:
            self._cache[path] = (stamp, sections)
        return sections

    def sections(self) -> List[DocSection]:
        return [section for path in self._files() for section in self._read(path)]

    def open_work(self, limit: int = 3) -> List[str]:
        """The board's open threads, in the operator's priority order."""
        items: List[str] = []
        board = self.root / BOARD_PATH
        if not board.is_file():
            return items
        for section in self._read(board):
            if not section.title.lower().startswith(_OPEN_WORK_HEADING):
                continue
            for line in section.text.splitlines():
                numbered = _NUMBERED.match(line)
                if numbered:
                    items.append(numbered.group("text"))
                elif items and line.startswith("  "):
                    items[-1] += f" {line.strip()}"
        return [plain_text(item) for item in items[:limit]]

    def find(
        self, subjects: Sequence[str], *, max_chars: int = 300, one_word_is_enough: bool = False
    ) -> Optional[Dict[str, str]]:
        """The passage that covers most of the subject words, or None when no document really does.

        Set one_word_is_enough when these documents are already known to be what the question is about.
        """
        words = {word for word in subjects if word}
        sections = self.sections()
        if not words or not sections:
            return None
        patterns = {word: word_pattern(word) for word in words}
        found = []
        for section in sections:
            label = f"{Path(section.path).stem.replace('-', ' ')} {section.title}"
            in_label = {word for word, pattern in patterns.items() if pattern.search(label)}
            in_text = {word for word, pattern in patterns.items() if pattern.search(section.text)}
            found.append((section, in_label, in_text))
        weight = {
            word: math.log(1 + len(sections) / (1 + sum(word in label | text for _, label, text in found)))
            for word in words
        }
        known = {word for _, in_label, in_text in found for word in in_label | in_text}
        total = sum(weight[word] for word in (known if one_word_is_enough else words))
        names = {word for word, pattern in patterns.items() if _is_name(pattern, sections)}
        best, best_score = None, 0.0
        for section, in_label, in_text in found:
            matched = in_label | in_text
            if sum(weight[word] for word in matched) < _MIN_COVERAGE * total:
                continue
            # One shared word is a coincidence unless the section is about it or it is a project's name.
            if not one_word_is_enough and len(matched) < 2 and not in_label and not matched & names:
                continue
            score = sum(weight[word] for word in in_text) + 1.5 * sum(weight[word] for word in in_label)
            if score > best_score:
                best, best_score = section, score
        if best is None:
            return None
        return {
            "path": best.path,
            "title": best.title,
            "text": self._best_passage(best.text, patterns, weight, max_chars),
        }

    @staticmethod
    def _best_passage(text: str, patterns, weight, max_chars: int) -> str:
        blocks = [block for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)", text) if block.strip()]
        if not blocks:
            return ""
        scores = [sum(weight[word] for word, pattern in patterns.items() if pattern.search(block)) for block in blocks]
        start = scores.index(max(scores))
        passage = ""
        for block in blocks[start:]:
            passage = f"{passage} {plain_text(block)}".strip()
            if len(passage) >= max_chars:
                break
        return _clip(passage, max_chars)


project_docs = ProjectDocs(paths.root)
