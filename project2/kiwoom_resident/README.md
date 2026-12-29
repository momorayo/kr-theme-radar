# P2 Kiwoom resident process

P2 launches this process on demand in the logged-in Windows desktop session.
The OCX is owned by one 32-bit Python process. P2 communicates only over
127.0.0.1:18765 with a per-user token stored under `%LOCALAPPDATA%`.

The process starts without opening the login dialog. P2's previous-close
collection action sends `ensure_connected`; if the Kiwoom session is down,
`CommConnect()` opens the login UI. After successful login, the same request
continues to the `GetMasterLastPrice` batch lookup.

Requires Windows, Kiwoom OpenAPI+ and 32-bit Python 3.12 with PyQt5 QAxContainer.
The P2 bridge currently uses the Python path configured in
`project2/scripts/kiwoom_resident_bridge.py`.
