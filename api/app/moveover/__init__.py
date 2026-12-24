"""Moving a customer over from another provider (docs/MOVE-OVER.md): a list of a phone system, read from files, checked line by line and put into the
draft for a person to look at. Never published from here. Off unless MOVE_OVER_IMPORT says so.

- `files.py`: reads what somebody uploaded, as text nobody has to trust.
- `sources.py`: the formats that can be read. Today one, PhotonVox's own template; another provider's export is one more class there.
- `check.py`: checks the rows against each other and the draft, and makes the draft they would give.
"""
