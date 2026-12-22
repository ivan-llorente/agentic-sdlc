"""A new context for every review, including retries."""
from typing import Protocol

from review_domain import Context, Plan, Review


class Reader(Protocol):
    def read(self, review: Review) -> Context: ...


def prepare(review: Review, reader: Reader) -> Plan:
    return reader.read(review).plan(review)
