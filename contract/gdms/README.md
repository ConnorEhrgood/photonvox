# GDMS: the requests PhotonVox sends and the answers it reads

Samples for `api/app/gdms/client.py`, pinned by `api/tests/unit/test_gdms_contract.py`: every request PhotonVox builds has exactly a sample's
fields, every sample answer is read as PhotonVox expects, and the fake GDMS (`api/tests/fake_gdms.py`) answers with at least a sample's fields.

Each file's `_source` says where it came from: `reference` (Grandstream's GDMS API reference, read 2026-12-12) or `verified` (the real API
answered this shape, read only, 2026-12-12). `_method` and `_path` say which call a request sample is for; `_list` holds a request whose body is
a list; `_form` and `_file` hold a request sent as a multipart form (`device/config/xml`: the text fields and the file's field, name and content). Values that would identify a person, and every token, were replaced. docs/GDMS.md explains each call.
