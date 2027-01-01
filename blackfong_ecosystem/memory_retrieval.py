"""Semantic retrieval orchestration behind ConversationMemoryService."""

from __future__ import annotations
import re
import time
from typing import Any, Dict, List, Sequence
from .component_map import component_map
from .project_docs import project_docs, word_pattern
from .retrieval_profiles import retrieval_profile_settings
from .storage import NullVectorStore


# Words that carry a conversation but name nothing to look up.
CONVERSATIONAL_WORDS = frozenset(
    """
    a about again all also am an and any are as at be been being but by can could day did do does doing
    done for from get give go going good got great had has have hello help her here hey hi him his how i
    if in into is it its just know let like look make many may maybe me mean mine more morning much my
    explain feedback more need night no not provide towards now of off oh ok okay on one or our out over please really right said same say see
    she should show so some something still sure talk tell thank thanks that the their them then there
    these they thing things think this those time to today tonight too up us very want was way we well
    were what when where which who why will with work working would yeah yes you your daise
    hows ive im lets thats theres whats whens wheres whos youre
    """.split()
)
_THIRD_PARTY_PATH = re.compile(r"(?:^|[\\/])(?:site-packages|node_modules|\.?venv[^\\/]*)[\\/]", re.IGNORECASE)
_STRONG_RELEVANCE = 0.5


def subject_words(query: str) -> set[str]:
    """Words in a message that name something the knowledge index could hold."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"['\u2019.]", "", str(query or "").lower()))
    return {word for word in words if len(word) > 2 and word not in CONVERSATIONAL_WORDS}


_ASKS = re.compile(
    r"\?|^\W*(?:(?:hey|ok|okay|so|and|but|now|please|daise)\W+)*(?:what|whats|who|whos|why|how|hows|when|where|which|can|could"
    r"|would|will|should|do|does|did|is|are|am|was|were|has|have|tell|explain|describe|show|list|find|summari[sz]e"
    r"|give|compare|check|look|read|open|help)\b",
    re.IGNORECASE,
)

_ABOUT_THEMSELVES = re.compile(r"^\W*(?:\w+\W+){0,2}(?:i|im|ive|i['\u2019](?:m|ve|ll|d)|we|weve|we['\u2019](?:re|ve|ll))\b", re.IGNORECASE)
_WANTS_TO_KNOW = re.compile(r"\b(?:to (?:know|hear|learn|understand|find out)|wonder(?:ing)?|curious)\b", re.IGNORECASE)


def wants_a_lookup(query: str, subjects: set[str], previous_reply: str = "") -> bool:
    """Whether an ordinary message is about something the records could answer.

    Two shared words turned "This is a test message" into a report on prompt assembly, and "explain the
    layers", about her own last reply, into one on map layers. What they say about themselves asks for
    nothing either: "I made another improvement" was answered from the deployment record. Naming a part of the
    system still brings its facts, from the component map.
    """
    if not _ASKS.search(str(query or "")):
        remark = _ABOUT_THEMSELVES.search(str(query or "")) and not _WANTS_TO_KNOW.search(str(query or ""))
        return len(subjects) >= 3 and not remark
    if len(subjects) != 1:
        return True
    used = word_pattern(next(iter(subjects))).findall(str(previous_reply or ""))
    # A capitalized word is a project's name, which its document explains better than her last reply did.
    return not used or any(word[0].isupper() for word in used)


def is_on_subject(hit: Dict[str, Any], subjects: set[str], hinted_collections: Sequence[str]) -> bool:
    """Whether a nearest neighbour is about the question, rather than merely the least distant."""
    if hit.get("collection") and hit["collection"] in hinted_collections:
        return True
    text = f"{hit.get('title') or ''} {hit.get('text') or ''}"
    shared = sum(1 for word in subjects if word_pattern(word).search(text))
    # A shelf the question does not name, such as a comic series or a course, holds pages of everyday
    # words. Two of them, "blue" and "sky", do not make a page about the question.
    enough = 1 if float(hit.get("relevance") or 0.0) >= _STRONG_RELEVANCE else 2
    return shared >= enough and (enough == 1 or not hit.get("collection"))


class SemanticRetrieval:
    def _project_document_context(
        self, subjects: set[str], *, query: str
    ) -> Dict[str, Any] | None:
        """Answer from the project's documents as they are on disk now, ahead of the slower index."""
        started = time.perf_counter()
        found = project_docs.find(sorted(subjects | set(re.findall(r"\b\d+\b", query))))
        return self._live_file_context(found, kind="project-doc", query=query, started=started)

    def _component_context(self, query: str) -> Dict[str, Any] | None:
        """Answer a question about the system's own parts from the component map."""
        started = time.perf_counter()
        found = component_map.find(query)
        bundle = self._live_file_context(found, kind="component", query=query, started=started)
        if bundle is not None:
            bundle["context"] = (
                f"From the O.B.E.O.S. component map. These are recorded facts, so answer from them:\n{found['text']}"
            )
            bundle["from_component_map"] = True
        return bundle

    def _live_file_context(
        self, found: Dict[str, str] | None, *, kind: str, query: str, started: float
    ) -> Dict[str, Any] | None:
        if found is None:
            return None
        hit = self._annotate_semantic_hit(
            {
                "id": f"{kind}:{found['path']}#{found['title']}",
                "text": found["text"],
                "relevance": 1.0,
                "metadata": {"title": found["title"], "path": found["path"]},
            },
            query_tokens=self._tokenize(query),
            retrieval_profile="standard",
        )
        if hit is None:
            return None
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        return {
            "hits": [hit],
            "citations": [dict(hit["citation"])],
            "context": f"From {found['path']}, \"{found['title']}\":\n{found['text']}",
            "timing_ms": {
                "embedding": None,
                "vector_query": 0.0,
                "rerank_bounding": 0.0,
                "total_retrieval": elapsed,
            },
        }

    def _retrieve_semantic_context(
        self,
        *,
        query: str,
        retrieval_profile: str,
        skip_vector_search: bool,
        previous_reply: str = "",
    ) -> Dict[str, Any]:
        settings = retrieval_profile_settings(retrieval_profile)
        empty = {
            "hits": [],
            "citations": [],
            "context": "",
            "timing_ms": {
                "embedding": None,
                "vector_query": 0.0,
                "rerank_bounding": 0.0,
                "total_retrieval": 0.0,
            },
        }
        if (
            skip_vector_search
            or not settings.get("include_semantic")
            or not str(query or "").strip()
        ):
            return empty

        # Ordinary chat only. A search always returns neighbours, so small talk would otherwise be
        # answered from whatever the index holds most of. Deep and architecture turns ask for breadth.
        subjects = subject_words(query)
        hinted_collections = self._detect_collection_hints(query)
        ordinary_chat = retrieval_profile == "standard"
        if ordinary_chat:
            component = self._component_context(query)
            if component is not None:
                return component
            if subjects and not hinted_collections and not wants_a_lookup(query, subjects, previous_reply):
                return empty
        if ordinary_chat and subjects and not hinted_collections:
            document = self._project_document_context(subjects, query=query)
            if document is not None:
                return document
        if isinstance(self.vector_store, NullVectorStore):
            return empty

        vector_k = int(settings.get("vector_k") or 0)
        if vector_k <= 0:
            return empty

        query_tokens = self._tokenize(query)
        if ordinary_chat and not subjects and not hinted_collections:
            return empty
        query_started = time.perf_counter()
        try:
            results = self.vector_store.search(query, k=max(vector_k * 3, vector_k))
        except Exception:
            results = []
        query_completed = time.perf_counter()

        rerank_started = time.perf_counter()
        annotated_hits: List[Dict[str, Any]] = []
        for collection in hinted_collections:
            summary_hit = self._collection_summary_hit(
                collection,
                query=query,
                query_tokens=query_tokens,
                retrieval_profile=retrieval_profile,
            )
            if summary_hit is not None:
                annotated_hits.append(summary_hit)
        for result in self._search_hinted_collection_results(
            query=query,
            hinted_collections=hinted_collections,
            retrieval_profile=retrieval_profile,
            limit=max(vector_k * 2, vector_k),
        ):
            enriched = self._annotate_semantic_hit(
                result,
                query_tokens=query_tokens,
                retrieval_profile=retrieval_profile,
                hinted_collections=hinted_collections,
            )
            if enriched is not None:
                annotated_hits.append(enriched)
        for result in results:
            # Stored work items already reach ordinary chat through global memory.
            if ordinary_chat and (result.get("metadata") or {}).get("memory_type"):
                continue
            enriched = self._annotate_semantic_hit(
                result,
                query_tokens=query_tokens,
                retrieval_profile=retrieval_profile,
                hinted_collections=hinted_collections,
            )
            if enriched is not None:
                annotated_hits.append(enriched)
        annotated_hits = [
            hit for hit in annotated_hits
            if not _THIRD_PARTY_PATH.search(str((hit.get("citation") or {}).get("source_path") or ""))
            and (not ordinary_chat or is_on_subject(hit, subjects, hinted_collections))
        ]
        deduped_hits = self._dedupe_semantic_hits(annotated_hits)
        deduped_hits.sort(
            key=lambda item: (float(item["score"]), float(item["relevance"])),
            reverse=True,
        )
        selected_hits = deduped_hits[: int(settings.get("citation_limit") or vector_k)]
        selected_hits = self._limit_collection_focused_hits(
            selected_hits,
            query=query,
            retrieval_profile=retrieval_profile,
            hinted_collections=hinted_collections,
        )
        context = self._render_retrieval_context(
            selected_hits,
            max_chars=int(settings.get("context_chars") or 0),
        )
        rerank_completed = time.perf_counter()
        return {
            "hits": selected_hits,
            "citations": [dict(item["citation"]) for item in selected_hits],
            "context": context,
            "timing_ms": {
                "embedding": None,
                "vector_query": round((query_completed - query_started) * 1000, 2),
                "rerank_bounding": round((rerank_completed - rerank_started) * 1000, 2),
                "total_retrieval": round((rerank_completed - query_started) * 1000, 2),
            },
        }
