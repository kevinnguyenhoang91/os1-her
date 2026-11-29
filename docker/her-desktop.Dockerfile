# A desktop for Her Computer (Paper 10) without Orgo: Xfce + TigerVNC (password auth, container-local)
# + websockify on :6080. See docs/local-quickstart.md, "Her Computer".
#
#   docker build -t os1-her-desktop -f docker/her-desktop.Dockerfile docker
#   docker run -d --name os1-her-desktop --restart unless-stopped --shm-size=256m \
#     -p 127.0.0.1:6080:6080 -e VNC_PASSWORD=<8 chars> os1-her-desktop
FROM debian:stable-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      tigervnc-standalone-server tigervnc-tools xfce4 xfce4-terminal dbus-x11 websockify \
    && rm -rf /var/lib/apt/lists/* && useradd -m her
USER her
ENV DISPLAY=:1
CMD set -e; mkdir -p ~/.vnc; printf '%s\n' "${VNC_PASSWORD:?set VNC_PASSWORD}" | vncpasswd -f > ~/.vnc/passwd; chmod 600 ~/.vnc/passwd; \
    Xvnc :1 -geometry 1920x1080 -depth 24 -rfbport 5901 -localhost yes -SecurityTypes VncAuth -PasswordFile ~/.vnc/passwd & \
    sleep 1; dbus-launch startxfce4 >/dev/null 2>&1 & \
    exec websockify 0.0.0.0:6080 localhost:5901
