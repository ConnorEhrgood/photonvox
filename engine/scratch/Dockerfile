# A disposable FusionPBX engine (docs/ENGINE.md, "Scratch engines"): the live engine's versions, built the way the FusionPBX install script
# built production and staging, in a container on LXC 800. For proofs that must never run on live-a or on staging's demo: what
# `upgrade.php --defaults` does, the domain-scoped creation of a new domain, the guarded add-domain command, the restore drill.
#
# FusionPBX 5.5.12 and its optional apps are cloned at the pins engine/staging/build.sh uses; the install script's own templates at its pin.
# FreeSWITCH is not compiled here: its binaries, modules and libraries come from staging (FreeSWITCH 1.11.5, 4bd5e80),
# copied by `engine/scratch/scratch.sh fetch-switch` (8 kHz sounds only; no configuration, no secret). /etc/freeswitch is made from
# FusionPBX's template, as the install script does. Never a carrier: the container has no gateway, and its SIP ports are not published.
FROM debian:12@sha256:b67460dbc208490b4a9bc304fbf64bdbba683ac535343686e2fe5639eeffd9e6

ARG INSTALL_REV=1d4100b95f90dfbb2206f681b0774a1925cf906f
ARG FUSIONPBX_REV=0d7a9866f98cf63b9e1d6f5e8db52fc72f1b6049
ARG PIN_DATE=2026-07-31
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8

RUN echo 'APT::Install-Recommends "0";' > /etc/apt/apt.conf.d/99-no-recommends \
 && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg git sudo lsb-release procps less unzip \
 && install -d /etc/apt/keyrings \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor -o /etc/apt/keyrings/pgdg.gpg \
 && echo "deb [signed-by=/etc/apt/keyrings/pgdg.gpg] http://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
 && curl -fsSL https://packages.sury.org/php/apt.gpg | gpg --dearmor -o /etc/apt/keyrings/sury-php-8.x.gpg \
 && echo "deb [signed-by=/etc/apt/keyrings/sury-php-8.x.gpg] https://packages.sury.org/php/ bookworm main" > /etc/apt/sources.list.d/php.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-18 \
    php8.2-cli php8.2-common php8.2-curl php8.2-gd php8.2-imap php8.2-inotify php8.2-ldap php8.2-mbstring php8.2-odbc php8.2-pgsql \
    php8.2-snmp php8.2-sqlite3 php8.2-xml \
    python3 sqlite3 libsrtp2-1 libminiupnpc17 libnatpmp1 \
    libglib2.0-0 libtheora0 libbrotli1 libssl3 libldap-2.5-0 libjxl0.7 libicu72 zlib1g ocl-icd-libopencl1 libzvbi0 libzstd1 libzmq5 \
    libxvidcore4 libxrender1 libxml2 libxfixes3 libxext6 libxdmcp6 libxcb1 libxcb-shm0 libxcb-render0 libxcb-dri3-0 libxau6 libx265-199 \
    libx264-164 libx11-xcb1 libx11-6 libwebpmux3 libwebp7 libvpx7 libvorbisfile3 libvorbisenc2 libvorbis0a libvdpau1 libva2 libva-x11-2 \
    libva-drm2 libuuid1 libunistring2 libudfread0 libtwolame0 libtinfo6 libtiff6 libthai0 libtasn1-6 libswscale6 libswresample4 \
    libsvtav1enc1 libstdc++6 libssh2-1 libssh-gcrypt-4 libsrt1.5-gnutls libsqlite3-0 libspeexdsp1 libspeex1 libsoxr0 libsodium23 \
    libsndfile1 libsnappy1v5 libshout3 libshine3 libselinux1 libsasl2-2 librtmp1 librsvg2-2 librist4 librav1e0 librabbitmq4 libpsl5 \
    libpq5 libpng16-16 libpixman-1-0 libpgm-5.3-0 libpcre2-8-0 libpangoft2-1.0-0 libpangocairo-1.0-0 libpango-1.0-0 libp11-kit0 libopus0 \
    libopenmpt0 libopenjp2-7 libogg0 libnuma1 libnorm1 libnghttp2-14 libnettle8 libmpg123-0 libmp3lame0 libmount1 libmfx1 libmemcached11 \
    libmd0 libmbedcrypto7 liblzma5 liblua5.2-0 liblerc4 libldns3 liblcms2-2 libkrb5support0 libkrb5-3 libkeyutils1 libk5crypto3 \
    libjpeg62-turbo libjbig0 libidn2-0 libhwy1 libhogweed6 libhashkit2 libharfbuzz0b libgssapi-krb5-2 libgsm1 libgraphite2-3 \
    libgpg-error0 libgomp1 libgnutls30 libgmp10 libgme0 libgdk-pixbuf-2.0-0 libgcrypt20 libgcc-s1 libfribidi0 libfreetype6 libfontconfig1 \
    libflac12 libffi8 libexpat1 libedit2 libdrm2 libdeflate0 libdav1d6 libdatrie1 libcurl4 libcom-err2 libcodec2-1.0 libcjson1 \
    libchromaprint1 libcairo2 libcairo-gobject2 libbz2-1.0 libbsd0 libbluray2 libblkid1 libavutil57 libavformat59 libavcodec59 libaom3 \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

# FusionPBX at production's version, its optional apps as the install script clones them (applications.sh), and the script's templates.
RUN git clone -q -b 5.5 https://github.com/fusionpbx/fusionpbx.git /var/www/fusionpbx && git -C /var/www/fusionpbx checkout -q "$FUSIONPBX_REV" \
 && cd /var/www/fusionpbx/app \
 && for a in transcribe speech language_model device_logs; do \
      git clone -q "https://github.com/fusionpbx/fusionpbx-app-$a.git" "$a" && git -C "$a" checkout -q "$(git -C "$a" rev-list -1 --before=$PIN_DATE HEAD)"; done \
 && git clone -q https://github.com/fusionpbx/fusionpbx-install.sh.git /usr/src/fusionpbx-install.sh \
 && git -C /usr/src/fusionpbx-install.sh checkout -q "$INSTALL_REV" \
 && (cd /var/www/fusionpbx && git rev-parse HEAD > /usr/src/fusionpbx.rev; for a in app/transcribe app/speech app/language_model app/device_logs; do \
      echo "$a $(git -C $a rev-parse HEAD)"; done >> /usr/src/fusionpbx.rev) \
 && find /var/www/fusionpbx -name .git -prune -exec rm -rf {} + \
 && mkdir -p /var/cache/fusionpbx && chown -R www-data:www-data /var/www/fusionpbx /var/cache/fusionpbx

# FreeSWITCH as built on staging, then its configuration from FusionPBX's template (switch/conf-copy.sh).
ADD freeswitch-staging.tgz /
RUN ldconfig && freeswitch -version \
 && mkdir -p /etc/freeswitch /var/lib/freeswitch/storage/voicemail /var/lib/freeswitch/recordings /var/lib/freeswitch/db /var/log/freeswitch \
    /var/run/freeswitch /usr/share/freeswitch/scripts \
 && cp -R /var/www/fusionpbx/app/switch/resources/conf/* /etc/freeswitch \
 && chown -R www-data:www-data /etc/freeswitch /var/lib/freeswitch /usr/share/freeswitch /var/log/freeswitch /var/run/freeswitch

COPY install.sh entrypoint.sh /usr/local/sbin/
COPY vox_agent.py /opt/vox-agent/vox_agent.py
RUN sh /usr/local/sbin/install.sh

EXPOSE 5432 8780
ENTRYPOINT ["/bin/bash", "/usr/local/sbin/entrypoint.sh"]
