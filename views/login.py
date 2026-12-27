import streamlit as st

from tracker import auth

_, middle, _ = st.columns([1, 2, 1])
with middle:
    st.title("Nurse sign in")
    if not auth.password_set():
        st.error(
            "The app is locked until NURSE_PASSWORD is set in its secrets. "
            "See `.streamlit/secrets.toml.example`."
        )
        st.stop()
    with st.form("login"):
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in", type="primary"):
            if auth.sign_in(password):
                st.rerun()
            st.error("That password is not right.")
