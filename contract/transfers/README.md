# Transfers: moving numbers in from another provider

`samples.json` holds one example of every answer of the transfers' routes (docs/PORTING.md, "API"): `attention` and `draft` are whole transfers as staff's page gets them, `list`, `check` and `days` the staff
lists, `customer` what `GET /tenants/{id}/transfers` says, `me_features` what `GET /me` says while NUMBER_TRANSFERS is on, and `refusals` three refusals that carry more than a sentence. All names and numbers are made up.
`api/tests/api/test_transfers_contract.py` builds the same situations and fails when an answer has other keys or other kinds of values. The web app's tests draw their pages from it.
