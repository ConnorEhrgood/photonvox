# Phone buttons: the models' shapes

`shapes.json` is what `GET /tenants/{id}/buttons` says of every phone model PhotonVox knows (`api/app/buttons/shapes.py`, without `used`): the blocks of keys beside each screen, the pages, and the side
modules. The web app's tests and screenshots draw their phones from it. `api/tests/unit/test_buttons.py` fails when the two differ.
