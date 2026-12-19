"""Cancellation belongs to one chat turn, never to the whole browser session."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event

_active = ContextVar("risklens_turn", default=None)


def cancelled():
    event = _active.get()
    return event is not None and event.is_set()


def checkpoint():
    if cancelled():
        from streamlit.runtime.scriptrunner import StopException
        raise StopException()


@contextmanager
def running_turn(event: Event):
    token = _active.set(event)
    try:
        checkpoint()
        yield
        checkpoint()
    finally:
        _active.reset(token)
