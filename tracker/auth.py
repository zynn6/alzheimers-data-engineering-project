"""One shared password in front of the nurse pages."""

from __future__ import annotations

import hmac
import threading
import time

import streamlit as st

from .config import load_settings

GUESS_DELAY = 1.0
_one_at_a_time = threading.Lock()


def password_set() -> bool:
    return bool(load_settings().nurse_password)


def signed_in() -> bool:
    return password_set() and bool(st.session_state.get("signed_in"))


def sign_in(password: str) -> bool:
    with _one_at_a_time:  # wrong guesses queue up, which makes guessing slow
        ok = password_set() and hmac.compare_digest(
            password.encode(), load_settings().nurse_password.encode()
        )
        if not ok:
            time.sleep(GUESS_DELAY)
    st.session_state.signed_in = ok
    return ok


def sign_out() -> None:
    st.session_state.clear()
