"""Search presentations in the local catalog."""

from src.catalog import search_index


def search_presentations(topic, limit=5):
    return search_index(topic, limit)
