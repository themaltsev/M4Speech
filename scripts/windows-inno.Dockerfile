# Legacy isolated Inno-only image. The supported Windows EXE/Setup release build
# does not use this Docker/Wine image; use windows-latest via build.sh instead.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive WINEDEBUG=-all WINEPREFIX=/opt/wine-inno WINEARCH=win32
RUN dpkg --add-architecture i386 \
 && apt-get update \
 && apt-get install -y --no-install-recommends wine32:i386 wine wget ca-certificates xvfb xauth \
 && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /opt/wine-inno /opt/inno \
 && wget -q -O /tmp/innosetup.exe https://files.jrsoftware.org/is/6/innosetup-6.7.4.exe \
 && xvfb-run -a wine /tmp/innosetup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=C:\\InnoSetup \
 && rm -f /tmp/innosetup.exe
ENTRYPOINT ["xvfb-run", "-a", "wine", "C:\\InnoSetup\\ISCC.exe"]
