from typing import Protocol


class _MentionEntity(Protocol):
    offset: int
    length: int


class _MentionNameEntity(Protocol):
    user_id: int


def _is_mention_entity(entity: object) -> bool:
    cls_name = type(entity).__name__
    return cls_name == "MessageEntityMention" or getattr(entity, "_type", "") == "mention"


def _is_mention_name_entity(entity: object) -> bool:
    cls_name = type(entity).__name__
    return cls_name == "MessageEntityMentionName" or getattr(entity, "_type", "") == "mention_name"


def is_mention_of_user(
    text: str | None,
    entities: list,
    my_username: str,
    my_user_id: int,
) -> bool:
    if not text or not entities:
        return False

    my_username_lower = my_username.lower().lstrip("@")

    for entity in entities:
        if _is_mention_entity(entity):
            mention_text = text[entity.offset : entity.offset + entity.length]
            mention_text = mention_text.lstrip("@").lower()
            if mention_text == my_username_lower:
                return True
        elif _is_mention_name_entity(entity):
            if getattr(entity, "user_id", None) == my_user_id:
                return True

    return False


def is_reply_to_user(replied_msg_sender_id: int | None, my_user_id: int) -> bool:
    if replied_msg_sender_id is None:
        return False
    return replied_msg_sender_id == my_user_id
