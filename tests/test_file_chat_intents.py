from blackfong_ecosystem.file_chat_intents import parse_file_chat_intent


def test_create_file_content_containing_remember_is_a_proposal():
    intent = parse_file_chat_intent(
        "Create file `notes.txt` with content:\nOffline-first systems remember what they do."
    )

    assert intent is not None
    assert intent.action == "propose"
    assert intent.path == "notes.txt"
    assert intent.proposed_content == "Offline-first systems remember what they do."
