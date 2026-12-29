# deploy

`caddy/vox.caddy` is PhotonVox's site file for the shared proxy on the Photon host: the names, the body limits and what stays out of the access log. The proxy belongs to the `photonboard` repository. The
file is copied into its `deploy/caddy/sites/` by hand, then `caddy validate` and `caddy reload`; the proxy is never recreated for it. The commands are in
[DEPLOY.md](../docs/DEPLOY.md#setting-up-a-new-host).

Everything else a deploy uses is `scripts/deploy.sh` and the compose files at the root.
