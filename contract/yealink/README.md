# Yealink: the requests PhotonVox sends to the redirect service and the answers it reads

Samples for `api/app/yealink/rps.py`, checked by `api/tests/unit/test_yealink_rps.py`: every request PhotonVox builds has only fields the sample has, and
every sample answer is read as PhotonVox expects.

All of them are copied from Yealink's reference, "Open API for Yealink Management Cloud Service (V4X)", version of 2026-12-04, sections 1.2, 1.3 and 5.1
(<https://support.yealink.com/docs/yealink-management-cloud-service-ymcs/open-api-for-yealink-management-cloud-service-v4x-device-management/c0966bbacb51405397c55290c2925f65>,
read 2026-12-23). Nothing here was ever answered by the real service: PhotonVox has no account there yet (docs/YEALINK.md, section 9).

`calls.json`: per call its method, path, request body, the status and body of the answer, and `optional`, fields of the request table that the example leaves out.
