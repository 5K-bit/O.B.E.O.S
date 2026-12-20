from __future__ import annotations

from blackfong_ecosystem.orchestrator import SemanticSearch


class CaptureCollection:
    def __init__(self, response=None):
        self.response = response
        self.added = None

    def add(self, **payload):
        self.added = payload

    def query(self, **_kwargs):
        return self.response


def test_store_reasoning_trace_includes_agent_name_metadata():
    collection = CaptureCollection()
    search = object.__new__(SemanticSearch)
    search.collection = collection

    search.store_reasoning_trace(
        "trace-1",
        {"agent_name": "jarvis", "user_input": "status", "final_decision": "ready"},
    )

    assert collection.added["metadatas"][0]["agent_name"] == "jarvis"


def test_search_accepts_legacy_metadata_without_agent_name():
    collection = CaptureCollection(
        {
            "documents": [["Agent: jarvis | User Input: status | Final Decision: ready"]],
            "metadatas": [[
                {
                    "event_id": "trace-legacy",
                    "user_input": "status",
                    "final_decision": "ready",
                    "confidence": 0.9,
                    "timestamp": 123,
                }
            ]],
            "ids": [["trace-legacy"]],
            "distances": [[0.1]],
        }
    )
    search = object.__new__(SemanticSearch)
    search.collection = collection

    results = search.search_similar_traces("status")

    assert results == [
        {
            "event_id": "trace-legacy",
            "agent_name": "unknown",
            "user_input": "status",
            "final_decision": "ready",
            "confidence": 0.9,
            "timestamp": 123,
            "similarity_score": 0.1,
        }
    ]
