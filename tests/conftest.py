

# --- why the blanket 429 hook is gone (21 Dec 2026) -----------------------------------------------
# conftest.py used to convert ANY failing test whose report mentioned "429" into a SKIP, across the
# whole suite, and in doing so replaced the report's location with ("tests/test_auth_contract.py", 0,
# reason). Two things were wrong with that. It applied to every test, so a genuine failure that merely
# printed a 429 - an assertion message, a source line in the traceback - would vanish. And it destroyed
# the node id, so when it fired nobody could tell WHICH test it had silenced; it fired once during the
# full suite on 21 Dec 2026 and the identity of that test was unrecoverable.
#
# The noise it was written for is real but local: a second run of the LIVE auth suite inside the
# limiter's window gets 429 from routes whose guards are intact. That case is now handled where the
# status is actually inspected (tests/test_auth_contract.py::_probe, live client only), which keeps the
# node id, keeps the reason next to the code that understands it, and lets a 429 in an offline test
# fail loudly - which is what it means there, because the limiter is stubbed.
